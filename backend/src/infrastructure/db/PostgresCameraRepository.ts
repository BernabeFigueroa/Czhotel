import { Pool, PoolClient } from 'pg';
import { Shift } from '../../domain/entities/Shift';
import {
  CameraRoomChange, CameraStatus, CameraStay, CameraSyncData, CameraWarning, CuandoFoto, DayControl, DetectadaConFotos,
  GatePass, ICameraRepository,
} from '../../application/ports/ICameraRepository';
import { ControlEntradas, controlarEntradas, PasoEntrada } from '../../domain/controlarEntradas';
import { compararRegistros, Registrada } from '../../domain/compararRegistros';

const TABLA_INEXISTENTE = '42P01';
const COLUMNA_INEXISTENTE = '42703';
const SENAL_RECIENTE_MIN = 3;
const DIAS_FOTOS = 15;
const MARGEN_IMAGEN_MS = 5 * 60_000;

interface RoomRow {
  id: number;
  nombre: string;
  estado_actual: string;
  turno_actual_inicio: Date | null;
  vehiculo: string;
}

/** `camara` es ENTRADA o SALIDA. */
type PasoBarrera = PasoEntrada & { camara: string };

interface CoberturaRow {
  camara: string;
  desde: Date;
  hasta: Date;
  habitaciones: number[];
}

/** Guarda lo que envía el detector y, solo en las habitaciones pasadas a cámara, lleva el registro. */
export class PostgresCameraRepository implements ICameraRepository {
  constructor(private pool: Pool) {}

  async usaCamara(habitacionId: number): Promise<boolean> {
    try {
      const res = await this.pool.query('SELECT 1 FROM camara_habitaciones WHERE habitacion_id = $1', [habitacionId]);
      return res.rows.length > 0;
    } catch (error: any) {
      if (error.code === TABLA_INEXISTENTE) return false; // sin instalar: todo sigue con el switch
      throw error;
    }
  }

  async cambiarRegistro(habitacionId: number, registro: 'camara' | 'switch'): Promise<void> {
    if (registro === 'switch') {
      await this.pool.query('DELETE FROM camara_habitaciones WHERE habitacion_id = $1', [habitacionId]);
      return;
    }
    await this.transaccion(async (db) => {
      const room = (await db.query('SELECT estado_actual FROM habitaciones WHERE id = $1 FOR UPDATE', [habitacionId])).rows[0];
      if (!room) throw new Error(`No existe la habitación ${habitacionId}`);
      const camara = await db.query(
        `SELECT 1 FROM camara_latidos WHERE $1 = ANY(habitaciones)
         AND recibido > NOW() - make_interval(mins => $2) AND ultima_imagen > NOW() - make_interval(mins => $2)`,
        [habitacionId, SENAL_RECIENTE_MIN]);
      if (camara.rows.length === 0) throw new Error(`La cámara de la habitación ${habitacionId} no está enviando imagen`);
      const abierta = await db.query(
        'SELECT 1 FROM camara_estadias WHERE habitacion_id = $1 AND fin IS NULL', [habitacionId]);
      if (room.estado_actual !== 'LIBRE' || abierta.rows.length > 0) {
        throw new Error(`La habitación ${habitacionId} está ocupada. Hacé el cambio cuando esté libre`);
      }
      await db.query(
        'INSERT INTO camara_habitaciones (habitacion_id) VALUES ($1) ON CONFLICT DO NOTHING', [habitacionId]);
    });
  }

  async sincronizar(datos: CameraSyncData): Promise<CameraRoomChange[]> {
    const cambios = await this.transaccion(async (db) => {
      // De a un envío por vez: un reintento no se cruza con el envío original.
      await db.query(`SELECT pg_advisory_xact_lock(hashtext('camaras_sincronizar'))`);
      const vigente = await this.guardarLatidos(db, datos);
      const motos = new Set<number>(); // reconocidas en este envío; después manda lo que corrija recepción
      for (const estadia of datos.estadias) {
        if (await this.guardarEstadia(db, estadia)) motos.add(estadia.habitacion);
      }
      for (const aviso of datos.avisos) await this.guardarAviso(db, aviso);

      const estados = new Map(vigente ? datos.estados.map((e) => [e.habitacion, e.desde]) : []);
      const habitaciones = [...new Set([...datos.estadias.map((e) => e.habitacion), ...estados.keys()])].sort((a, b) => a - b);
      const cambios: CameraRoomChange[] = [];
      for (const id of habitaciones) {
        const cambio = await this.actualizarHabitacion(db, id, estados.get(id), motos.has(id), datos.enviado);
        if (cambio) cambios.push(cambio);
      }
      return cambios;
    });
    await this.guardarPosiciones(datos);
    return cambios;
  }

  /** Fuera de la transacción: si todavía no se crearon las columnas, el registro sigue igual. */
  private async guardarPosiciones({ enviado, camaras }: CameraSyncData): Promise<void> {
    try {
      for (const c of camaras) {
        await this.pool.query(
          'UPDATE camara_latidos SET posicion = $2, posicion_desde = $3 WHERE camara = $1 AND enviado = $4',
          [c.id, c.posicion?.estado ?? null, c.posicion?.desde ?? null, enviado]);
      }
    } catch (error: any) {
      if (error.code !== COLUMNA_INEXISTENTE) throw error;
    }
  }

  async guardarPasos(pasos: GatePass[]): Promise<void> {
    await this.transaccion(async (db) => {
      for (const p of pasos) {
        await db.query(
          'INSERT INTO camara_pasos (id, camara, momento, vehiculo) VALUES ($1, $2, $3, $4) ON CONFLICT (id) DO NOTHING',
          [p.id, p.camara, p.momento, p.vehiculo]);
      }
    });
  }

  async guardarFoto(id: string, cual: CuandoFoto, jpg: Buffer): Promise<boolean> {
    if (cual === 'aviso') return this.guardarFotoAviso(id, jpg);
    const res = await this.pool.query(
      `INSERT INTO camara_fotos (estadia_id, cual, tomada, jpg)
       SELECT id, $2::text, CASE WHEN $2::text = 'fin' THEN COALESCE(fin, NOW()) ELSE inicio END, $3 FROM camara_estadias WHERE id = $1
       ON CONFLICT (estadia_id, cual) DO UPDATE SET jpg = EXCLUDED.jpg RETURNING 1`,
      [id, cual, jpg]);
    return res.rows.length > 0;
  }

  private async guardarFotoAviso(id: string, jpg: Buffer): Promise<boolean> {
    try {
      const res = await this.pool.query(
        `INSERT INTO camara_fotos_avisos (aviso_id, tomada, jpg) SELECT id, inicio, $2 FROM camara_avisos WHERE id = $1
         ON CONFLICT (aviso_id) DO UPDATE SET jpg = EXCLUDED.jpg RETURNING 1`, [id, jpg]);
      return res.rows.length > 0;
    } catch (error: any) {
      if (error.code === TABLA_INEXISTENTE) return false; // falta crearla: el detector sigue con las demás fotos
      throw error;
    }
  }

  async leerFoto(id: string, cual: CuandoFoto): Promise<Buffer | null> {
    if (cual === 'aviso') {
      const foto = await this.pool.query(
        'SELECT jpg FROM camara_fotos_avisos WHERE aviso_id = $1 AND tomada > NOW() - make_interval(days => $2)', [id, DIAS_FOTOS]);
      return foto.rows[0]?.jpg ?? null;
    }
    const res = await this.pool.query(
      `SELECT jpg FROM camara_fotos WHERE estadia_id = $1 AND cual = $2 AND tomada > NOW() - make_interval(days => $3)`,
      [id, cual, DIAS_FOTOS]);
    return res.rows[0]?.jpg ?? null;
  }

  async borrarFotosVencidas(): Promise<void> {
    for (const tabla of ['camara_fotos', 'camara_fotos_avisos']) {
      try {
        await this.pool.query(`DELETE FROM ${tabla} WHERE tomada <= NOW() - make_interval(days => $1)`, [DIAS_FOTOS]);
      } catch (error: any) {
        if (error.code !== TABLA_INEXISTENTE) throw error;
      }
    }
  }

  async controlDelDia(fecha: string): Promise<DayControl> {
    const ahora = new Date();
    const desde = new Date(`${fecha}T07:00:00-03:00`);
    const hasta = new Date(desde.getTime() + 86_400_000);
    // Un día de margen a cada lado, para no cortar lo que cruza las 07:00.
    const rango = [new Date(desde.getTime() - 86_400_000), new Date(hasta.getTime() + 86_400_000)];

    const [latidos, estadias, turnos, ocupadas, cobertura, avisos, pasos, avisosConFoto] = await Promise.all([
      this.pool.query(
        `SELECT l.camara, l.habitaciones, l.ultima_imagen, l.recibido, to_jsonb(l) AS fila,
           ARRAY(SELECT habitacion_id FROM camara_habitaciones WHERE habitacion_id = ANY(l.habitaciones) ORDER BY 1) AS registro
         FROM camara_latidos l ORDER BY l.camara`),
      this.pool.query(
        `SELECT e.*, (e.turno_id IS NOT NULL OR (h.habitacion_id IS NOT NULL AND COALESCE(e.fin, NOW()) > h.activa_desde)) AS registra_camara,
           ARRAY(SELECT cual FROM camara_fotos f WHERE f.estadia_id = e.id
                 AND f.tomada > NOW() - make_interval(days => $3) ORDER BY cual DESC) AS fotos
         FROM camara_estadias e LEFT JOIN camara_habitaciones h ON h.habitacion_id = e.habitacion_id
         WHERE e.inicio < $2 AND COALESCE(e.fin, NOW()) > $1`, [...rango, DIAS_FOTOS]),
      this.pool.query(
        `SELECT t.habitacion_id, t.hora_inicio, t.hora_fin, t.tipo FROM turnos t
         LEFT JOIN camara_habitaciones h ON h.habitacion_id = t.habitacion_id
         WHERE t.hora_inicio < $2 AND t.hora_fin > $1 AND (h.activa_desde IS NULL OR t.hora_fin <= h.activa_desde)
           AND NOT EXISTS (SELECT 1 FROM camara_estadias e WHERE e.turno_id = t.id)`, rango),
      this.pool.query(
        `SELECT id, turno_actual_inicio FROM habitaciones WHERE estado_actual = 'OCUPADA' AND turno_actual_inicio IS NOT NULL
         AND turno_actual_inicio < $1 AND id NOT IN (SELECT habitacion_id FROM camara_habitaciones)`, [rango[1]]),
      this.pool.query('SELECT camara, desde, hasta, habitaciones FROM camara_cobertura WHERE desde < $2 AND hasta > $1', rango),
      this.pool.query(
        `SELECT id, habitacion_id AS habitacion, inicio, fin FROM camara_avisos
         WHERE estadia_id IS NULL AND inicio >= $1 AND inicio < $2 ORDER BY inicio DESC`, [desde, hasta]),
      this.leerPasos(rango),
      this.leerAvisosConFoto(rango),
    ]);

    const conCamara = new Set<number>(cobertura.rows.flatMap((c) => c.habitaciones));
    const registradas: Registrada[] = [
      ...turnos.rows.map((t) => ({ habitacion: t.habitacion_id, inicio: t.hora_inicio, fin: t.hora_fin, tipo: t.tipo })),
      ...ocupadas.rows.map((o) => ({ habitacion: o.id, inicio: o.turno_actual_inicio, fin: null, tipo: 'TURNO' as const })),
    ].filter((r) => conCamara.has(r.habitacion)); // sin cámara no hay nada que comparar
    const detectadas: DetectadaConFotos[] = estadias.rows.map((e) => ({
      id: e.id, habitacion: e.habitacion_id, inicio: e.inicio, inicioIncierto: e.inicio_incierto, fin: e.fin,
      finIncierto: e.fin_incierto, precioBase: Number(e.precio_base), registraCamara: e.registra_camara,
      vehiculo: e.vehiculo, fotos: e.fotos, minutosSinImagen: Math.floor(Number(e.segundos_sin_imagen) / 60),
    }));
    const tuvoImagen = (habitacion: number, ini: Date, fin: Date) => cobertura.rows.some((c) =>
      c.habitaciones.includes(habitacion) && c.desde.getTime() <= ini.getTime() + MARGEN_IMAGEN_MS
      && c.hasta.getTime() >= fin.getTime() - MARGEN_IMAGEN_MS);

    return {
      fecha,
      camaras: latidos.rows.map((l): CameraStatus => {
        const reciente = (t: Date | null) => !!t && ahora.getTime() - t.getTime() < SENAL_RECIENTE_MIN * 60_000;
        const estado = !reciente(l.recibido) ? 'sin_conexion' : !reciente(l.ultima_imagen) ? 'sin_imagen' : 'funciona';
        const ultima = estado === 'sin_conexion' ? l.recibido : l.ultima_imagen;
        return { id: l.camara, habitaciones: l.habitaciones, estado, desde: estado === 'funciona' ? null : ultima, llevaRegistroDe: l.registro,
          // Por jsonb, para que funcione aunque todavía falten las columnas.
          posicion: estado === 'funciona' && l.fila.posicion ? { estado: l.fila.posicion, desde: new Date(l.fila.posicion_desde) } : null };
      }),
      // Lo cobra el turno en que se van, así que también decide el día.
      estadias: detectadas.filter((e) => (e.fin ?? ahora) >= desde && (e.fin ?? ahora) < hasta)
        .sort((a, b) => a.inicio.getTime() - b.inicio.getTime()),
      ocupaciones: detectadas.map((e) => e.inicio).filter((inicio) => inicio >= desde && inicio < hasta),
      comparaciones: compararRegistros(detectadas, registradas, tuvoImagen, ahora)
        .filter((c) => c.inicio >= desde && c.inicio < hasta),
      entradas: this.controlarEntradas(pasos, detectadas, latidos.rows, cobertura.rows, desde, hasta, ahora),
      avisos: avisos.rows.map((a) => ({ ...a, conFoto: avisosConFoto.has(a.id) })),
    };
  }

  private async leerAvisosConFoto(rango: Date[]): Promise<Set<string>> {
    try {
      const res = await this.pool.query(
        `SELECT aviso_id FROM camara_fotos_avisos
         WHERE tomada >= $1 AND tomada < $2 AND tomada > NOW() - make_interval(days => $3)`, [...rango, DIAS_FOTOS]);
      return new Set(res.rows.map((f) => f.aviso_id));
    } catch (error: any) {
      if (error.code === TABLA_INEXISTENTE) return new Set();
      throw error;
    }
  }

  /** Null si todavía no se creó la tabla: el resto de la sección funciona igual. */
  private async leerPasos(rango: Date[]): Promise<PasoBarrera[] | null> {
    try {
      const res = await this.pool.query('SELECT id, camara, momento, vehiculo FROM camara_pasos WHERE momento >= $1 AND momento < $2', rango);
      return res.rows;
    } catch (error: any) {
      if (error.code === TABLA_INEXISTENTE) return null;
      throw error;
    }
  }

  private controlarEntradas(
    pasos: PasoBarrera[] | null, detectadas: DetectadaConFotos[], latidos: { habitaciones: number[] }[],
    cobertura: CoberturaRow[], desde: Date, hasta: Date, ahora: Date,
  ): ControlEntradas | null {
    if (!pasos) return null;
    const de = <T extends { camara: string }>(barrera: string, filas: T[]) => filas.filter((f) => f.camara === barrera);
    const deEntrada = de('ENTRADA', cobertura);
    const entraron = de('ENTRADA', pasos), salieron = de('SALIDA', pasos);
    const cuentaSalida = salieron.length > 0 || de('SALIDA', cobertura).length > 0;
    if (entraron.length === 0 && deEntrada.length === 0 && !cuentaSalida) return null;
    const cubre = (filas: CoberturaRow[], ini: Date, fin: Date) => filas.some((c) =>
      c.desde.getTime() <= ini.getTime() + MARGEN_IMAGEN_MS && c.hasta.getTime() >= fin.getTime() - MARGEN_IMAGEN_MS);
    const habitaciones = [...new Set(latidos.flatMap((l) => l.habitaciones))];
    const control = controlarEntradas(
      entraron, detectadas,
      (ini, fin) => habitaciones.every((h) => cubre(cobertura.filter((c) => c.habitaciones.includes(h)), ini, fin)),
      (ini, fin) => cubre(deEntrada, ini, fin), ahora);
    const delDia = (momento: Date) => momento >= desde && momento < hasta;
    return {
      pasos: control.pasos.filter((p) => delDia(p.momento)),
      sinVehiculo: control.sinVehiculo.filter((e) => delDia(e.inicio)),
      salidas: cuentaSalida ? salieron.filter((p) => delDia(p.momento)).sort((a, b) => a.momento.getTime() - b.momento.getTime()) : null,
    };
  }

  /** Devuelve false si el envío es más viejo que el último recibido: no refleja lo que se ve ahora. */
  private async guardarLatidos(db: PoolClient, { enviado, camaras }: CameraSyncData): Promise<boolean> {
    let vigente = true;
    for (const c of camaras) {
      // Pasados 5 minutos se acepta igual, por si se corrigió hacia atrás el reloj de la PC.
      const res = await db.query(
        `INSERT INTO camara_latidos (camara, habitaciones, ultima_imagen, enviado) VALUES ($1, $2, $3, $4)
         ON CONFLICT (camara) DO UPDATE SET habitaciones = EXCLUDED.habitaciones,
           ultima_imagen = EXCLUDED.ultima_imagen, enviado = EXCLUDED.enviado, recibido = NOW()
         WHERE camara_latidos.enviado < EXCLUDED.enviado OR camara_latidos.recibido < NOW() - INTERVAL '5 minutes'
         RETURNING 1`,
        [c.id, c.habitaciones, c.ultimaImagen, enviado]);
      vigente = vigente && res.rows.length > 0;
      if (c.imagenDesde && c.ultimaImagen) {
        await db.query(
          `INSERT INTO camara_cobertura (camara, desde, hasta, habitaciones) VALUES ($1, $2, $3, $4)
           ON CONFLICT (camara, desde) DO UPDATE SET hasta = GREATEST(camara_cobertura.hasta, EXCLUDED.hasta)`,
          [c.id, c.imagenDesde, c.ultimaImagen, c.habitaciones]);
      }
    }
    return vigente;
  }

  /** Devuelve si con este envío se supo que el vehículo es una moto. */
  private async guardarEstadia(db: PoolClient, e: CameraStay): Promise<boolean> {
    const previa = (await db.query('SELECT vehiculo FROM camara_estadias WHERE id = $1', [e.id])).rows[0];
    await db.query(
      `INSERT INTO camara_estadias (id, version, camara, habitacion_id, inicio, inicio_incierto, fin, fin_incierto,
         segundos_sin_imagen, vehiculo, precio_base)
       SELECT $1, $2, $3, h.id, $5, $6, $7, $8, $9, $10, h.precio_base FROM habitaciones h WHERE h.id = $4
       ON CONFLICT (id) DO UPDATE SET version = EXCLUDED.version, fin = EXCLUDED.fin,
         fin_incierto = EXCLUDED.fin_incierto, segundos_sin_imagen = EXCLUDED.segundos_sin_imagen,
         vehiculo = EXCLUDED.vehiculo
       WHERE camara_estadias.version < EXCLUDED.version`,
      [e.id, e.version, e.camara, e.habitacion, e.inicio, e.inicioIncierto, e.fin, e.finIncierto,
        Math.round(e.segundosSinImagen), e.vehiculo]);
    return e.vehiculo === 'moto' && !previa?.vehiculo;
  }

  private async guardarAviso(db: PoolClient, a: CameraWarning): Promise<void> {
    await db.query(
      `INSERT INTO camara_avisos (id, version, camara, habitacion_id, inicio, fin, estadia_id)
       VALUES ($1, $2, $3, $4, $5, $6, $7)
       ON CONFLICT (id) DO UPDATE SET version = EXCLUDED.version, fin = EXCLUDED.fin, estadia_id = EXCLUDED.estadia_id
       WHERE camara_avisos.version < EXCLUDED.version`,
      [a.id, a.version, a.camara, a.habitacion, a.inicio, a.fin, a.estadiaId]);
  }

  /** `desde`: hora en que se ve ocupada, null si no lo está, undefined si no se sabe. */
  private async actualizarHabitacion(
    db: PoolClient, id: number, desde: Date | null | undefined, motoNueva: boolean, ahora: Date,
  ): Promise<CameraRoomChange | null> {
    const room: RoomRow | undefined = (await db.query(
      `SELECT h.id, h.nombre, h.estado_actual, h.turno_actual_inicio, h.vehiculo
       FROM habitaciones h JOIN camara_habitaciones c ON c.habitacion_id = h.id WHERE h.id = $1 FOR UPDATE OF h`,
      [id])).rows[0];
    if (!room) return null; // sigue con el switch

    // 1. Estadías cerradas que todavía no son un turno, en orden.
    const cerradas = await db.query(
      `SELECT e.id, e.inicio, e.fin, e.vehiculo FROM camara_estadias e
       JOIN camara_habitaciones c ON c.habitacion_id = e.habitacion_id
       WHERE e.habitacion_id = $1 AND e.fin > c.activa_desde AND e.turno_id IS NULL ORDER BY e.inicio`, [id]);
    let ocupadaDesde = room.estado_actual === 'OCUPADA' ? room.turno_actual_inicio : null;
    let vehiculo = room.vehiculo;
    for (const e of cerradas.rows) {
      const enPanel = ocupadaDesde?.getTime() === e.inicio.getTime();
      const turnoId = await this.crearTurno(db, id, e.inicio, e.fin, enPanel ? vehiculo : aPanel(e.vehiculo));
      await db.query('UPDATE camara_estadias SET turno_id = $1 WHERE id = $2', [turnoId, e.id]);
      if (ocupadaDesde && ocupadaDesde < e.fin) ocupadaDesde = null;
    }

    // 2. Cómo está ahora: manda lo que se ve y, si no hay imagen, la última estadía abierta.
    const abierta = (await db.query(
      `SELECT inicio FROM camara_estadias e WHERE habitacion_id = $1 AND fin IS NULL
       AND NOT EXISTS (SELECT 1 FROM camara_estadias o WHERE o.habitacion_id = $1 AND o.inicio > e.inicio)
       ORDER BY inicio DESC LIMIT 1`, [id])).rows[0];
    const anterior = ocupadaDesde;
    if (desde !== undefined) ocupadaDesde = desde;
    else if (abierta) ocupadaDesde = abierta.inicio;

    if (anterior && !ocupadaDesde) {
      // Entró y salió antes de confirmarse. Si se cargó algo, queda registrado como turno.
      const consumos = await db.query(
        'SELECT 1 FROM consumos WHERE habitacion_id = $1 AND turno_id IS NULL LIMIT 1', [id]);
      if (consumos.rows.length > 0) await this.crearTurno(db, id, anterior, ahora, vehiculo);
    }

    const mismaEntrada = ocupadaDesde?.getTime() === anterior?.getTime();
    if (!ocupadaDesde || !mismaEntrada) vehiculo = 'AUTO';
    if (ocupadaDesde && vehiculo === 'AUTO' && motoNueva) vehiculo = 'MOTO';

    const estado = ocupadaDesde ? 'OCUPADA' : 'LIBRE';
    if (estado === room.estado_actual && vehiculo === room.vehiculo
      && ocupadaDesde?.getTime() === room.turno_actual_inicio?.getTime()) return null;
    await db.query(
      `UPDATE habitaciones SET estado_actual = $1, turno_actual_inicio = $2, limpieza_inicio = NULL, vehiculo = $3,
       updated_at = NOW() WHERE id = $4`, [estado, ocupadaDesde, vehiculo, id]);
    return { roomId: id, nombre: room.nombre, nuevoEstado: estado, turnoInicio: ocupadaDesde?.toISOString() ?? null, vehiculo };
  }

  private async crearTurno(db: PoolClient, id: number, inicio: Date, fin: Date, vehiculo: string): Promise<number> {
    const hasta = fin < inicio ? inicio : fin;
    const minutos = Shift.calculateDurationMinutes(inicio, hasta);
    // Siempre es un turno, aunque dure 15 minutos o menos: para limpiar no se baja la cortina.
    const turno = await db.query(
      `INSERT INTO turnos (habitacion_id, hora_inicio, hora_fin, duracion_minutos, fecha, tipo, vehiculo)
       VALUES ($1, $2, $3, $4, $5, 'TURNO', $6) RETURNING id`,
      [id, inicio, hasta, minutos, Shift.toArgentinaDateString(hasta), vehiculo]);
    // Tras un corte de internet pueden llegar varias juntas: cada consumo va con la que correspondía.
    await db.query(
      `UPDATE consumos SET turno_id = $1 WHERE habitacion_id = $2 AND turno_id IS NULL AND created_at < COALESCE(
         (SELECT MIN(inicio) FROM camara_estadias WHERE habitacion_id = $2 AND inicio >= $3), 'infinity')`,
      [turno.rows[0].id, id, hasta]);
    return turno.rows[0].id;
  }

  private async transaccion<T>(tarea: (db: PoolClient) => Promise<T>): Promise<T> {
    const db = await this.pool.connect();
    try {
      await db.query('BEGIN');
      const resultado = await tarea(db);
      await db.query('COMMIT');
      return resultado;
    } catch (error) {
      await db.query('ROLLBACK').catch(() => undefined);
      throw error;
    } finally {
      db.release();
    }
  }
}

function aPanel(vehiculo: string | null): string {
  return vehiculo === 'moto' ? 'MOTO' : 'AUTO';
}
