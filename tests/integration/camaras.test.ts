import { randomUUID } from 'crypto';
import fs from 'fs';
import http from 'http';
import { createRequire } from 'module';
import { AddressInfo } from 'net';
import path from 'path';
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { HandleTuyaStatusReportUseCase } from '../../backend/src/application/use-cases/HandleTuyaStatusReport';
import { AutoSwitchOffJob } from '../../backend/src/infrastructure/cron/AutoSwitchOffJob';
import { PostgresCameraRepository } from '../../backend/src/infrastructure/db/PostgresCameraRepository';
import {
  PostgresProductRepository, PostgresRoomRepository, PostgresShiftRepository,
} from '../../backend/src/infrastructure/db/PostgresRepositories';
import { createDetectorRouter } from '../../backend/src/infrastructure/http/detectorRouter';
import { createEstelaRouter } from '../../backend/src/infrastructure/http/estelaRouter';
import { createHttpServer } from '../../backend/src/infrastructure/http/server';

// Borra y crea tablas: solo acepta una base local. Ej.: postgres://postgres:x@localhost:5433/prueba
const url = process.env.TEST_DATABASE_URL ?? '';
const esLocal = /^postgres(ql)?:\/\/[^@]*@(localhost|127\.0\.0\.1)[:/]/.test(url);
const backend = path.resolve(__dirname, '../../backend');
const CLAVE = 'c'.repeat(40);
const CLAVE_ESTELA = 'clave de prueba';
const MIN = 60_000;

describe.skipIf(!esLocal)('Registro por cámaras', () => {
  let pool: any, camaras: PostgresCameraRepository, server: http.Server, base: string;
  let sse: { broadcast: ReturnType<typeof vi.fn> };
  let tuya: HandleTuyaStatusReportUseCase, rooms: PostgresRoomRepository;
  let t0: number, secuencia: number;

  beforeAll(() => {
    const { Pool } = createRequire(path.join(backend, 'package.json'))('pg');
    pool = new Pool({ connectionString: url });
  });
  afterAll(() => pool?.end());

  const sql = (archivo: string) => pool.query(fs.readFileSync(path.join(backend, 'src/infrastructure/db', archivo), 'utf8'));
  const filas = async (consulta: string, valores: any[] = []) => (await pool.query(consulta, valores)).rows;
  const hora = (min: number) => new Date(t0 + min * MIN).toISOString();

  beforeEach(async () => {
    await pool.query('DROP SCHEMA public CASCADE; CREATE SCHEMA public');
    await sql('schema.sql');
    await sql('camaras.sql');
    t0 = Date.now() - 600 * MIN;
    secuencia = Date.now();
    camaras = new PostgresCameraRepository(pool);
    rooms = new PostgresRoomRepository(pool);
    const shifts = new PostgresShiftRepository(pool), products = new PostgresProductRepository(pool);
    sse = { broadcast: vi.fn() };
    const avisos = { sendShiftAlert: vi.fn(), sendDailySummary: vi.fn() };
    tuya = new HandleTuyaStatusReportUseCase(rooms, shifts, products, avisos as any, sse, camaras);
    server?.close();
    server = createHttpServer(rooms, shifts, products, sse as any, {} as any, 
      createDetectorRouter(camaras, sse, CLAVE), createEstelaRouter(camaras, CLAVE_ESTELA, true)).listen(0);
    base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  });
  afterAll(() => server?.close());

  const estadia = (inicio: number, fin: number | null, extra = {}) => ({
    id: randomUUID(), version: fin === null ? 1 : 2, camara: 'A', habitacion: 5, inicio: hora(inicio), inicioIncierto: false,
    fin: fin === null ? null : hora(fin), finIncierto: false, segundosSinImagen: 0, vehiculo: null, ...extra,
  });
  const enviar = (datos: any = {}, clave = CLAVE) => fetch(`${base}/api/detector/sync`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${clave}` },
    body: JSON.stringify({
      enviado: new Date(++secuencia).toISOString(),
      camaras: [{ id: 'A', habitaciones: [5, 6], ultimaImagen: new Date().toISOString() }],
      estados: [], estadias: [], avisos: [], ...datos,
    }),
  });
  const ve = (min: number | null) => ({ estados: [{ habitacion: 5, desde: min === null ? null : hora(min) }] });
  const ok = async (datos: any = {}) => expect((await enviar(datos)).status).toBe(200);
  const pasarACamara = async () => {
    await ok(ve(null));
    await camaras.cambiarRegistro(5, 'camara');
    await pool.query('UPDATE camara_habitaciones SET activa_desde = $1', [hora(0)]);
  };
  const vender = (producto = 2) => fetch(`${base}/api/rooms/5/consumption`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ productoId: producto }),
  });

  it('mientras sigue con el switch, la cámara guarda aparte y no toca nada', async () => {
    const antes = await filas('SELECT * FROM habitaciones ORDER BY id');
    await ok({ estadias: [estadia(1, 90)], ...ve(100) });
    expect(await filas('SELECT * FROM habitaciones ORDER BY id')).toEqual(antes);
    expect(await filas('SELECT * FROM turnos')).toEqual([]);
    expect(await filas('SELECT * FROM camara_estadias')).toHaveLength(1);
    expect(sse.broadcast).not.toHaveBeenCalled();

    const dispositivo = antes[4].tuya_device_id;
    await tuya.execute(dispositivo, true, t0);
    await tuya.execute(dispositivo, false, t0 + 60 * MIN);
    expect(await filas('SELECT * FROM turnos')).toHaveLength(1);
  });

  it('pasada a cámara, el turno se crea una sola vez y el switch ya no registra', async () => {
    await pasarACamara();
    const e = estadia(1, null);
    await ok(ve(1));
    expect((await rooms.findById(5))?.estadoActual).toBe('OCUPADA');
    expect((await vender()).status).toBe(200); // antes de los 5 minutos
    await ok({ estadias: [e], ...ve(1) });
    const cierre = { estadias: [{ ...e, version: 2, fin: hora(100) }], ...ve(null) };
    await ok(cierre);
    await ok(cierre);
    await ok({ estadias: [e] }); // versión vieja que llega tarde

    const turnos = await filas('SELECT * FROM turnos');
    expect(turnos).toHaveLength(1);
    expect(turnos[0]).toMatchObject({ habitacion_id: 5, duracion_minutos: 99, tipo: 'TURNO' });
    expect(turnos[0].hora_inicio.toISOString()).toBe(hora(1));
    expect((await rooms.findById(5))?.estadoActual).toBe('LIBRE');
    expect(await filas('SELECT turno_id FROM consumos')).toEqual([{ turno_id: turnos[0].id }]);
    const planilla = await (await fetch(`${base}/api/shifts?date=${turnos[0].fecha.toLocaleDateString('en-CA')}`)).json();
    expect(planilla[0].items[0].nombre).toBe('Cerveza');

    const { tuyaDeviceId } = (await rooms.findById(5))!;
    await tuya.execute(tuyaDeviceId, true, Date.now());
    expect((await rooms.findById(5))?.estadoActual).toBe('LIBRE');
  });

  it('un uso de 10 minutos es un turno con cámara y sigue siendo limpieza con switch', async () => {
    await pasarACamara();
    await ok({ estadias: [estadia(1, 11)], ...ve(null) });
    const { tuyaDeviceId } = (await rooms.findById(6))!;
    await tuya.execute(tuyaDeviceId, true, t0);
    await tuya.execute(tuyaDeviceId, false, t0 + 10 * MIN);
    expect(await filas('SELECT habitacion_id, duracion_minutos, tipo FROM turnos ORDER BY 1')).toEqual([
      { habitacion_id: 5, duracion_minutos: 10, tipo: 'TURNO' },
      { habitacion_id: 6, duracion_minutos: 10, tipo: 'LIMPIEZA' },
    ]);
  });

  it('una entrada que no se confirma no deja turno, pero no pierde lo vendido', async () => {
    await pasarACamara();
    await ok(ve(1));
    await ok(ve(null));
    expect(await filas('SELECT * FROM turnos')).toEqual([]);
    await ok(ve(599));
    await vender();
    await ok(ve(null));
    expect(await filas('SELECT tipo FROM turnos')).toEqual([{ tipo: 'TURNO' }]);
    expect(await filas('SELECT 1 FROM consumos WHERE turno_id IS NULL')).toEqual([]);
  });

  it('tras un corte de internet, cada consumo va con su estadía', async () => {
    await pasarACamara();
    await ok(ve(1));
    await vender(2);
    await pool.query('UPDATE consumos SET created_at = $1', [hora(20)]);
    await vender(3);
    await pool.query('UPDATE consumos SET created_at = $1 WHERE producto_id = 3', [hora(200)]);
    await ok({ estadias: [estadia(1, 90), estadia(150, 300), estadia(400, null)], ...ve(400) });
    const usos = await filas(`SELECT t.duracion_minutos, c.producto_id FROM turnos t
      LEFT JOIN consumos c ON c.turno_id = t.id ORDER BY t.hora_inicio`);
    expect(usos).toEqual([{ duracion_minutos: 89, producto_id: 2 }, { duracion_minutos: 150, producto_id: 3 }]);
    expect((await rooms.findById(5))?.turnoActualInicio?.toISOString()).toBe(hora(400));
  });

  it('sin imagen no cambia el panel, y un envío viejo no lo pisa', async () => {
    await pasarACamara();
    await ok(ve(1));
    await ok({});
    expect((await rooms.findById(5))?.estadoActual).toBe('OCUPADA');
    await ok({ ...ve(null), enviado: new Date(secuencia - 60_000).toISOString() });
    expect((await rooms.findById(5))?.estadoActual).toBe('OCUPADA');
  });

  it('dos envíos iguales al mismo tiempo no duplican', async () => {
    await pasarACamara();
    const datos = { estadias: [estadia(1, 90)] };
    await Promise.all([ok(datos), ok(datos), ok(datos)]);
    expect(await filas('SELECT * FROM turnos')).toHaveLength(1);
  });

  it('respeta el vehículo que corrigió recepción', async () => {
    await pasarACamara();
    await ok(ve(1));
    await rooms.updateVehicle(5, 'DIDI');
    const e = estadia(1, null, { vehiculo: 'auto' });
    await ok({ estadias: [e], ...ve(1) });
    await ok({ estadias: [{ ...e, version: 2, fin: hora(90) }], ...ve(null) });
    expect(await filas('SELECT vehiculo FROM turnos')).toEqual([{ vehiculo: 'DIDI' }]);
  });

  it('marca la moto aunque se la reconozca después de la entrada', async () => {
    await pasarACamara();
    await ok(ve(1));
    const e = estadia(1, null, { vehiculo: 'moto' });
    await ok({ estadias: [e], ...ve(1) });
    await ok({ estadias: [{ ...e, version: 2, fin: hora(90) }], ...ve(null) });
    expect(await filas('SELECT vehiculo FROM turnos')).toEqual([{ vehiculo: 'MOTO' }]);
  });

  it('guarda la tarifa del inicio aunque después cambie', async () => {
    const e = estadia(1, null);
    await ok({ estadias: [e] });
    await pool.query('UPDATE habitaciones SET precio_base = 99999 WHERE id = 5');
    await ok({ estadias: [{ ...e, version: 2, fin: hora(90) }] });
    expect(Number((await filas('SELECT precio_base FROM camara_estadias'))[0].precio_base)).toBe(40000);
  });

  it('solo pasa a cámara una habitación libre y con la cámara funcionando', async () => {
    await expect(camaras.cambiarRegistro(5, 'camara')).rejects.toThrow('no está enviando imagen');
    await ok({ estadias: [estadia(1, null)] });
    await expect(camaras.cambiarRegistro(5, 'camara')).rejects.toThrow('está ocupada');
    await expect(camaras.cambiarRegistro(99, 'camara')).rejects.toThrow('No existe');
    await pool.query('DELETE FROM camara_estadias');
    await camaras.cambiarRegistro(5, 'camara');
    expect(await camaras.usaCamara(5)).toBe(true);
    await camaras.cambiarRegistro(5, 'switch');
    expect(await camaras.usaCamara(5)).toBe(false);
  });

  it('el apagado a las 2 horas solo sigue en las que usan switch', async () => {
    await pasarACamara();
    await pool.query(`UPDATE habitaciones SET estado_actual = 'OCUPADA', turno_actual_inicio = $1 WHERE id IN (5, 6)`, [hora(0)]);
    const switchOff = vi.fn().mockResolvedValue(undefined);
    const job = new AutoSwitchOffJob(rooms, { switchOff }, camaras);
    (job as any).stopped = false;
    await job.check();
    expect(switchOff.mock.calls).toEqual([[(await rooms.findById(6))!.tuyaDeviceId]]);
  });

  it('rechaza claves y datos inválidos', async () => {
    expect((await enviar({}, 'otra')).status).toBe(401);
    expect((await enviar({ estadias: [{ ...estadia(90, null), fin: hora(1) }] })).status).toBe(400);
    expect((await enviar({ estadias: [{ id: "'; DROP TABLE turnos" }] })).status).toBe(400);
    expect(await filas('SELECT * FROM camara_latidos')).toEqual([]);
  });

  const ingresar = (clave = CLAVE_ESTELA) => fetch(`${base}/api/estela/sesion`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ clave }),
  });
  const cookie = async () => (await ingresar()).headers.get('set-cookie')!.split(';')[0];
  const JPG = Buffer.from([0xff, 0xd8, 1, 2]);
  const subirFoto = (id: string, cual: string, cuerpo = JPG, clave = CLAVE) => fetch(`${base}/api/detector/fotos/${id}/${cual}`, {
    method: 'PUT', headers: { 'Content-Type': 'image/jpeg', Authorization: `Bearer ${clave}` }, body: cuerpo,
  });

  it('sin la clave de Estela no se puede leer nada de las cámaras', async () => {
    const e = estadia(1, 90);
    await ok({ estadias: [e] });
    expect((await subirFoto(e.id, 'inicio')).status).toBe(200);
    const vencida = `chezz_estela=${Date.now() - 1}.${'0'.repeat(64)}`;
    const rutas = ['/api/estela/camaras?fecha=2026-12-29', `/api/estela/fotos/${e.id}/inicio`];
    for (const ruta of rutas) {
      const pedidos: Record<string, string>[] = [{}, { Cookie: vencida }, { Cookie: 'chezz_estela=%' }, { Authorization: `Bearer ${CLAVE}` }];
      for (const headers of pedidos) expect((await fetch(base + ruta, { headers })).status).toBe(401);
    }
    expect((await ingresar('otra')).status).toBe(401);
    const entrada = (await ingresar()).headers.get('set-cookie')!;
    expect(entrada).toMatch(/HttpOnly/);
    expect(entrada).toMatch(/Secure/);
    expect(entrada).toMatch(/SameSite=Strict/);
    const foto = await fetch(base + rutas[1], { headers: { Cookie: await cookie() } });
    expect(Buffer.from(await foto.arrayBuffer())).toEqual(JPG);
    expect(foto.headers.get('cache-control')).toContain('no-store');
  });

  it('frena los intentos de adivinar la clave', async () => {
    const sesion = await cookie();
    for (let i = 0; i < 20; i++) await ingresar('x');
    expect((await ingresar()).status).toBe(429);
    const res = await fetch(`${base}/api/estela/camaras?fecha=2026-12-29`, { headers: { Cookie: sesion } });
    expect(res.status).toBe(200); // quien ya entró sigue
  });

  it('las fotos exigen la clave del detector y se borran a los 15 días', async () => {
    const e = estadia(1, 90);
    expect((await subirFoto(e.id, 'inicio')).status).toBe(409);
    await ok({ estadias: [e] });
    expect((await subirFoto(e.id, 'inicio', JPG, 'otra')).status).toBe(401);
    expect((await subirFoto(e.id, 'inicio', Buffer.from('hola'))).status).toBe(400);
    expect((await subirFoto(e.id, 'otra')).status).toBe(400);
    await subirFoto(e.id, 'inicio');
    await subirFoto(e.id, 'fin');
    await pool.query(`UPDATE camara_fotos SET tomada = NOW() - INTERVAL '15 days 1 minute' WHERE cual = 'inicio'`);
    expect(await camaras.leerFoto(e.id, 'inicio')).toBeNull();
    await camaras.borrarFotosVencidas();
    expect(await filas('SELECT cual FROM camara_fotos')).toEqual([{ cual: 'fin' }]);
  });

  it('avisa si una cámara se movió, aunque falten las columnas', async () => {
    const latido = (posicion?: any, extra = {}) => ok({
      camaras: [{ id: 'A', habitaciones: [5, 6], ultimaImagen: new Date().toISOString(), posicion, ...extra }] });
    const leer = async () => (await camaras.controlDelDia('2026-12-20')).camaras[0];
    await latido({ estado: 'movida', desde: hora(10) });
    expect(await leer()).toMatchObject({ estado: 'funciona', posicion: { estado: 'movida', desde: new Date(hora(10)) } });
    await latido({ estado: 'distinta', desde: hora(10) }, { ultimaImagen: hora(0) });
    expect(await leer()).toMatchObject({ estado: 'sin_imagen', posicion: null }); // primero, que vuelva la imagen
    await latido(null);
    expect((await leer()).posicion).toBeNull();
    await latido({ estado: 'movida', desde: hora(10) });
    await latido(); // un detector anterior no la manda
    expect((await leer()).posicion).toBeNull();

    await pool.query('ALTER TABLE camara_latidos DROP COLUMN posicion, DROP COLUMN posicion_desde');
    await latido({ estado: 'movida', desde: hora(10) });
    expect(await leer()).toMatchObject({ estado: 'funciona', posicion: null });
  });

  it('muestra la foto de la persona vista en una cochera vacía', async () => {
    t0 = new Date('2026-12-20T07:00:00-03:00').getTime();
    const id = randomUUID();
    const aviso = { id, version: 1, camara: 'A', habitacion: 6, inicio: hora(10), fin: hora(11), estadiaId: null };
    const leer = async () => (await camaras.controlDelDia('2026-12-20')).avisos;
    expect((await subirFoto(id, 'aviso')).status).toBe(409);
    await ok({ avisos: [aviso] });
    expect(await leer()).toMatchObject([{ id, habitacion: 6, conFoto: false }]);
    expect((await subirFoto(id, 'aviso')).status).toBe(200);
    expect((await subirFoto(id, 'aviso')).status).toBe(200);
    await pool.query('UPDATE camara_fotos_avisos SET tomada = NOW()');
    expect((await fetch(`${base}/api/estela/fotos/${id}/aviso`)).status).toBe(401);
    const foto = await fetch(`${base}/api/estela/fotos/${id}/aviso`, { headers: { Cookie: await cookie() } });
    expect(Buffer.from(await foto.arrayBuffer())).toEqual(JPG);
    await pool.query(`UPDATE camara_fotos_avisos SET tomada = NOW() - INTERVAL '15 days 1 minute'`);
    expect(await camaras.leerFoto(id, 'aviso')).toBeNull();
    await camaras.borrarFotosVencidas();
    expect(await filas('SELECT 1 FROM camara_fotos_avisos')).toHaveLength(0);

    await pool.query('DROP TABLE camara_fotos_avisos'); // publicado antes de crear la tabla
    expect(await leer()).toMatchObject([{ id, conFoto: false }]);
    expect((await subirFoto(id, 'aviso')).status).toBe(409);
    await camaras.borrarFotosVencidas();
  });

  it('una estadía que cruza las 07:00 se cobra el día en que se va', async () => {
    t0 = new Date('2026-12-20T07:00:00-03:00').getTime();
    await ok({ estadias: [estadia(-60, 30), estadia(1380, 1500, { habitacion: 6 })] });
    const dia = async (fecha: string) => {
      const d = await camaras.controlDelDia(fecha);
      return [d.estadias.map((e) => e.habitacion), d.ocupaciones.map((o) => o.toISOString())];
    };
    expect(await dia('2026-12-19')).toEqual([[], [hora(-60)]]);
    expect(await dia('2026-12-20')).toEqual([[5], [hora(1380)]]);
    expect(await dia('2026-12-21')).toEqual([[6], []]);
  });

  it('compara cada habitación con su switch y avisa si falla la cámara', async () => {
    const fecha = '2026-12-20';
    t0 = new Date(`${fecha}T07:00:00-03:00`).getTime();
    await ok({
      camaras: [{ id: 'A', habitaciones: [5, 6], imagenDesde: hora(0), ultimaImagen: hora(700) }],
      estadias: [estadia(60, 150), estadia(300, 400, { habitacion: 6 }), estadia(1500, 1600)],
      avisos: [{ id: randomUUID(), version: 1, camara: 'A', habitacion: 6, inicio: hora(10), fin: hora(11), estadiaId: null }],
    });
    const turno = (h: number, a: number, b: number) => pool.query(
      `INSERT INTO turnos (habitacion_id, hora_inicio, hora_fin, duracion_minutos, fecha, tipo) VALUES ($1, $2, $3, $4, $5, 'TURNO')`,
      [h, hora(a), hora(b), b - a, fecha]);
    await turno(5, 65, 145);
    await turno(5, 500, 600);
    await turno(5, 800, 900); // después del corte de imagen
    await turno(9, 60, 150); // sin cámara
    const res = await fetch(`${base}/api/estela/camaras?fecha=${fecha}`, { headers: { Cookie: await cookie() } });
    const dia: any = await res.json();
    expect(dia.comparaciones.map((c: any) => [c.habitacion, c.resultado, c.montoARevisar])).toEqual([
      [5, 'sin_imagen', 0], [5, 'registrada_sin_detectar', 0], [6, 'detectada_sin_registrar', 35000], [5, 'coincide', 0],
    ]);
    expect(dia.avisos).toHaveLength(1);
    expect(dia.estadias.map((e: any) => [e.habitacion, e.inicio, e.precioBase])).toEqual([
      [5, hora(60), 40000], [6, hora(300), 35000], // la que empezó después de las 07:00 es del día siguiente
    ]);
    expect(dia.camaras).toMatchObject([{ id: 'A', estado: 'sin_imagen', llevaRegistroDe: [] }]);
  });

  it('controla los vehículos de la entrada contra las habitaciones', async () => {
    const fecha = '2026-12-20';
    t0 = new Date(`${fecha}T07:00:00-03:00`).getTime();
    const leer = () => camaras.controlDelDia(fecha);
    const pasar = (pasos: any[], clave = CLAVE) => fetch(`${base}/api/detector/pasos`, {
      method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${clave}` },
      body: JSON.stringify({ pasos }),
    }).then((r) => r.status);
    const paso = (min: number, vehiculo = 'auto') => ({ id: randomUUID(), camara: 'ENTRADA', momento: hora(min), vehiculo });

    await ok({
      camaras: [{ id: 'A', habitaciones: [5, 6], imagenDesde: hora(0), ultimaImagen: hora(700) }],
      estadias: [estadia(60, 150), estadia(300, 400, { habitacion: 6, segundosSinImagen: 5430 }), estadia(600, 650)],
    });
    expect((await leer()).entradas).toBeNull(); // sin cámara en la entrada no hay control

    await ok({ camaras: [{ id: 'ENTRADA', habitaciones: [], imagenDesde: hora(200), ultimaImagen: hora(700) }] });
    expect((await leer()).entradas!.salidas).toBeNull(); // la salida todavía no se cuenta
    const pasos = [paso(58), paso(298, 'moto'), paso(500), { ...paso(155), camara: 'SALIDA' }];
    expect(await pasar(pasos, 'otra')).toBe(401);
    expect(await pasar([{ ...pasos[0], vehiculo: 'persona' }])).toBe(400);
    expect(await pasar(pasos)).toBe(200);
    expect(await pasar(pasos)).toBe(200); // reenviar no duplica
    const { entradas } = await leer();
    expect(entradas!.pasos.map((p) => [p.vehiculo, p.resultado])).toEqual([
      ['auto', 'ocupo'], ['moto', 'ocupo'], ['auto', 'a_revisar'],
    ]);
    expect(entradas!.salidas!.map((p) => [p.vehiculo, p.momento])).toEqual([['auto', new Date(hora(155))]]);
    expect(entradas!.sinVehiculo).toEqual([{ habitacion: 5, inicio: new Date(hora(600)) }]);

    await pool.query('DROP TABLE camara_pasos'); // publicado antes de crear la tabla
    expect(await leer()).toMatchObject({ entradas: null, estadias: [{ minutosSinImagen: 0 }, { minutosSinImagen: 90 }, {}] });
    await ok({ estadias: [estadia(680, null)] });
  });

  it('lo que registra la cámara no se compara consigo mismo', async () => {
    await pasarACamara();
    await ok({ estadias: [estadia(1, 90)], ...ve(null) });
    const fechas = [hora(1 - 420 - 180), hora(1)].map((h) => h.slice(0, 10));
    const dias = await Promise.all([...new Set(fechas)].map((f) => camaras.controlDelDia(f)));
    expect(dias.flatMap((d) => d.comparaciones.map((c) => c.resultado))).toEqual(['registro_camara']);
    expect(dias[0].camaras[0].llevaRegistroDe).toEqual([5]);
  });

  it('sin las tablas nuevas, los switch siguen registrando', async () => {
    await pool.query('DROP TABLE camara_fotos_avisos, camara_fotos, camara_cobertura, camara_avisos, camara_latidos, camara_estadias, camara_habitaciones');
    const { tuyaDeviceId } = (await rooms.findById(5))!;
    await tuya.execute(tuyaDeviceId, true, Date.now());
    expect((await rooms.findById(5))?.estadoActual).toBe('OCUPADA');
    await camaras.borrarFotosVencidas();
  });
});
