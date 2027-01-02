import React, { useCallback, useEffect, useState } from 'react';
import { RoomDTO } from '../types';
import { VehicleIcon } from './VehicleIcon';

type CuandoFoto = 'inicio' | 'fin';

interface Estadia {
  id: string;
  habitacion: number;
  inicio: string;
  inicioIncierto: boolean;
  fin: string | null;
  finIncierto: boolean;
  precioBase: number;
  vehiculo: 'auto' | 'moto' | null;
  fotos: CuandoFoto[];
  /** Ausente si el servidor todavía no se actualizó. */
  minutosSinImagen?: number;
}

interface EstadoCamara {
  id: string;
  habitaciones: number[];
  estado: 'funciona' | 'sin_imagen' | 'sin_conexion';
  desde: string | null;
  llevaRegistroDe: number[];
  /** Nulo si está en su lugar. Ausente si el servidor todavía no se actualizó. */
  posicion?: { estado: 'movida' | 'distinta'; desde: string } | null;
}

interface Entradas {
  pasos: { id: string; momento: string; vehiculo: 'auto' | 'moto' }[];
  salidas: { id: string; momento: string; vehiculo: 'auto' | 'moto' }[] | null;
}

interface RegistroDelDia {
  fecha: string;
  camaras: EstadoCamara[];
  estadias: Estadia[];
  /** Null o ausente si todavía no se cuentan los vehículos de la entrada. */
  entradas?: Entradas | null;
  avisos: { id?: string; habitacion: number; inicio: string; fin: string; conFoto?: boolean }[];
  /** Hora de entrada de lo que se ocupó ese día. Ausente si el servidor todavía no se actualizó. */
  ocupaciones?: string[];
}

interface Foto {
  url: string;
  titulo: string;
}

interface CamarasViewProps {
  rooms: RoomDTO[];
  selectedDate: string;
  todayDate: string;
  onSelectDate: (date: string) => void;
  onSwitchToMainView: () => void;
  onSwitchToPlanilla: () => void;
}

// Mismos horarios que la planilla en papel, en minutos desde las 00:00.
const TURNOS = [
  { nombre: 'Turno Mañana', horario: '07:00 a 14:30 hs', incluye: (m: number) => m >= 420 && m < 870 },
  { nombre: 'Turno Tarde', horario: '14:30 a 22:00 hs', incluye: (m: number) => m >= 870 && m < 1320 },
  { nombre: 'Turno Noche', horario: '22:00 a 07:00 hs', incluye: (m: number) => m >= 1320 || m < 420 },
];

const turnoDe = (iso: string) => TURNOS.find((t) => t.incluye(minutoDelDia(iso)))!;
/** Lo cobra el turno en que se van; mientras sigue en curso, el actual. */
const turnoQueCobra = (e: Estadia) => turnoDe(e.fin ?? new Date().toISOString());

const REFRESCO_MS = 60_000;
const ZONA = 'America/Argentina/Buenos_Aires';
const formatoHora = new Intl.DateTimeFormat('es-AR', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: ZONA });
const formatoDia = new Intl.DateTimeFormat('es-AR', { day: '2-digit', month: '2-digit', timeZone: ZONA });
const hora = (iso: string) => formatoHora.format(new Date(iso));
const precio = (n: number) => '$' + Math.round(n).toLocaleString('es-AR');

function minutoDelDia(iso: string): number {
  const [h, m] = hora(iso).split(':').map(Number);
  return h * 60 + m;
}

function minutos(e: Estadia): number {
  const fin = e.fin ? new Date(e.fin).getTime() : Date.now();
  return Math.max(0, Math.floor((fin - new Date(e.inicio).getTime()) / 60_000));
}

// Con un hueco así la cámara no sabe si hubo un solo uso ni a qué hora terminó.
const SIN_IMAGEN_A_REVISAR = 15;
const aRevisar = (e: Estadia) => (e.minutosSinImagen ?? 0) >= SIN_IMAGEN_A_REVISAR;
/** Lo que se cobra: el tiempo que no se vio no suma turnos. */
const minutosVistos = (e: Estadia) => Math.max(0, minutos(e) - (aRevisar(e) ? e.minutosSinImagen! : 0));

// Todo uso es un turno; desde 160 min son 2 y después uno más cada 120, como en la planilla.
const cantidadTurnos = (min: number) => (min < 160 ? 1 : 2 + Math.floor((min - 160) / 120));

function duracion(min: number): string {
  const h = Math.floor(min / 60);
  if (h === 0) return `${min} min`;
  return min % 60 === 0 ? `${h} hs` : `${h} hs ${min % 60} min`;
}

const total = (e: Estadia) => e.precioBase * cantidadTurnos(minutosVistos(e));
const suma = (lista: Estadia[]) => lista.reduce((n, e) => n + total(e), 0);

function diaAnterior(fecha: string): string {
  const d = new Date(`${fecha}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() - 1);
  return d.toISOString().slice(0, 10);
}

function textoCamara(c: EstadoCamara): string {
  const cuando = c.posicion?.desde ?? c.desde;
  const desde = cuando ? ` desde el ${formatoDia.format(new Date(cuando))} a las ${hora(cuando)}` : '';
  if (c.posicion) {
    const nombre = c.habitaciones.length ? `las habitaciones ${c.habitaciones.join(', ')}` : `la ${c.id === 'SALIDA' ? 'salida' : 'entrada'}`;
    if (c.posicion.estado === 'distinta') return `La cámara de ${nombre} se ve distinta${desde}. Puede estar tapada o movida: conviene mirarla.`;
    const efecto = c.habitaciones.length ? 'Hasta que vuelva a su lugar no registra turnos nuevos.' : 'Mientras tanto puede contar mal los vehículos.';
    return `La cámara de ${nombre} se movió${desde}. ${efecto}`;
  }
  const problema = c.estado === 'sin_conexion' ? 'no manda datos' : 'no tiene imagen';
  if (c.habitaciones.length === 0) return `La cámara de la ${c.id === 'SALIDA' ? 'salida' : 'entrada'} ${problema}${desde}. Mientras tanto no cuenta vehículos.`;
  return `La cámara de las habitaciones ${c.habitaciones.join(', ')} ${problema}${desde}. Mientras tanto no registra turnos nuevos.`;
}

export const CamarasView: React.FC<CamarasViewProps> = ({
  rooms, selectedDate, todayDate, onSelectDate, onSwitchToMainView, onSwitchToPlanilla,
}) => {
  const [estado, setEstado] = useState<'cargando' | 'clave' | 'listo' | 'inactivo'>('cargando');
  const [datos, setDatos] = useState<RegistroDelDia | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [foto, setFoto] = useState<Foto[] | null>(null);

  const cargar = useCallback(async (senal?: AbortSignal) => {
    try {
      const res = await fetch(`/api/estela/camaras?fecha=${selectedDate}`, { signal: senal });
      if (res.status === 401) return setEstado('clave');
      if (res.status === 404) return setEstado('inactivo');
      if (!res.ok) throw new Error();
      const dia = await res.json();
      // Mientras se publica una versión nueva, el servidor puede responder todavía con la anterior.
      if (!Array.isArray(dia.estadias)) throw new Error();
      setDatos(dia);
      setError(null);
      setEstado('listo');
    } catch {
      if (!senal?.aborted) setError('No se pudieron traer los datos. Se vuelve a intentar en un minuto.');
    }
  }, [selectedDate]);

  useEffect(() => {
    const control = new AbortController();
    void cargar(control.signal);
    const reloj = setInterval(() => void cargar(control.signal), REFRESCO_MS);
    return () => { control.abort(); clearInterval(reloj); };
  }, [cargar]);

  const salir = async () => {
    await fetch('/api/estela/sesion', { method: 'DELETE' }).catch(() => undefined);
    setDatos(null);
    setEstado('clave');
  };

  // Datos de otra fecha: no mostrarlos mientras llegan los nuevos.
  const dia = datos?.fecha === selectedDate ? datos : null;
  const conProblemas = datos?.camaras.filter((c) => c.estado !== 'funciona' || c.posicion) ?? [];
  const ayer = diaAnterior(todayDate);
  const minutoActual = minutoDelDia(new Date().toISOString());
  const botonBarra = 'flex-1 lg:flex-none px-2 lg:px-4 py-2 font-black rounded-xl text-base lg:text-xl border-2 border-[#C9A227] text-[#F1ECE0] hover:bg-[#33302A]';

  return (
    <div className="planilla-wrapper min-h-screen bg-[#FBF9F2] text-[#22201A] pb-12 text-base lg:text-xl">
      <header className="lg:sticky lg:top-0 z-30 bg-[#2B2822] text-[#F1ECE0] border-b-4 border-[#C9A227] px-3 lg:px-4 py-3 shadow-md">
        <div className="max-w-7xl mx-auto flex flex-wrap items-center justify-between gap-3">
          <h1 className="w-full lg:w-auto font-black text-xl lg:text-3xl text-white tracking-wide">Registro de las cámaras</h1>
          <nav className="flex gap-2 w-full lg:w-auto">
            <button type="button" className={botonBarra} onClick={onSwitchToMainView}>Habitaciones</button>
            <button type="button" className={botonBarra} onClick={onSwitchToPlanilla}>Planilla</button>
            {estado === 'listo' && <button type="button" className={botonBarra} onClick={() => void salir()}>Salir</button>}
          </nav>
        </div>
      </header>

      <div className="max-w-7xl mx-auto px-2 lg:px-6 pt-3 lg:pt-5">
        {estado === 'inactivo' && <p className="estela-historical-notice">Esta sección todavía no está activada.</p>}
        {estado === 'clave' && <IngresoClave onIngreso={() => { setEstado('cargando'); void cargar(); }} />}
        {error && <p className="camaras-alerta" role="alert">{error}</p>}
        {estado === 'cargando' && !error && <p>Cargando…</p>}

        {estado === 'listo' && (
          <>
            {datos?.camaras.length === 0 && (
              <p className="camaras-alerta" role="alert">Las cámaras todavía no mandaron ningún dato.</p>
            )}
            {conProblemas.length === 1 && <p className="camaras-alerta" role="alert">{textoCamara(conProblemas[0])}</p>}
            {conProblemas.length > 1 && (
              <details className="camaras-alerta" role="alert">
                <summary>{conProblemas.length} cámaras con problemas</summary>
                {conProblemas.map((c) => <p key={c.id}>{textoCamara(c)}</p>)}
              </details>
            )}
            {!!datos?.camaras.length && conProblemas.length === 0 && (
              <p className="camaras-bien">Las cámaras funcionan bien.</p>
            )}

            <div className="bg-white border-2 border-[#DDD5BE] rounded-xl p-2.5 lg:p-4 shadow-sm mb-4 lg:mb-6 flex flex-wrap items-center justify-between gap-2.5 lg:gap-4">
              <div className="flex items-center gap-2 w-full lg:w-auto">
                <label htmlFor="camaras-fecha" className="sr-only lg:not-sr-only font-bold text-stone-700 lg:mr-1 lg:text-xl">Fecha:</label>
                {[[todayDate, 'Hoy'], [ayer, 'Ayer']].map(([fecha, texto]) => (
                  <button
                    key={texto}
                    type="button"
                    onClick={() => onSelectDate(fecha)}
                    className={`px-3 lg:px-4 py-2 font-black rounded-lg border text-base lg:text-lg ${
                      selectedDate === fecha
                        ? 'bg-[#2E7D32] text-white border-[#2E7D32] shadow'
                        : 'bg-stone-50 text-stone-700 border-stone-300 hover:bg-stone-100'
                    }`}
                  >
                    {texto}
                  </button>
                ))}
                <input
                  id="camaras-fecha"
                  type="date"
                  value={selectedDate}
                  onChange={(e) => e.target.value && onSelectDate(e.target.value)}
                  className="flex-1 lg:flex-none min-w-0 px-2 lg:px-3 py-2 border-2 border-stone-300 rounded-lg font-bold text-stone-800 bg-white text-base lg:text-lg"
                />
              </div>
              <div className="w-full lg:w-auto bg-[#FAF6EC] border-2 border-[#C9A227] rounded-xl px-3 lg:px-5 py-2 lg:py-3 flex items-center justify-between lg:justify-start gap-3 lg:gap-5 shadow-sm">
                <div>
                  <span className="block uppercase tracking-wider font-extrabold text-[#6B6552] text-xs lg:text-sm">Total según cámaras</span>
                  <span className="font-black text-[#1E3A22] text-2xl lg:text-4xl">{dia ? precio(suma(dia.estadias)) : '…'}</span>
                </div>
                <div className="border-l-2 border-[#DDD5BE] pl-3 lg:pl-5">
                  <span className="block uppercase tracking-wider font-extrabold text-[#6B6552] text-xs lg:text-sm">Movimientos</span>
                  <span className="font-black text-[#26241C] text-2xl lg:text-3xl">{dia ? dia.estadias.length : '…'}</span>
                </div>
              </div>
            </div>

            {!dia ? <p>Cargando…</p> : (
              <div className="space-y-4 lg:space-y-8">
                {TURNOS.map((turno) => (
                  <TurnoPlanilla
                    key={turno.nombre}
                    nombre={turno.nombre}
                    horario={turno.horario}
                    actual={selectedDate === todayDate && turno.incluye(minutoActual)}
                    filas={dia.estadias.filter((e) => turnoQueCobra(e) === turno)}
                    ocupadas={(dia.ocupaciones ?? dia.estadias.map((e) => e.inicio)).filter((inicio) => turnoDe(inicio) === turno).length}
                    entradas={dia.entradas && {
                      pasos: dia.entradas.pasos.filter((p) => turno.incluye(minutoDelDia(p.momento))),
                      salidas: dia.entradas.salidas && dia.entradas.salidas.filter((p) => turno.incluye(minutoDelDia(p.momento))),
                    }}
                    rooms={rooms}
                    onFoto={setFoto}
                  />
                ))}
                {dia.avisos.length > 0 && (
                  <details className="bg-white border-2 border-[#DDD5BE] rounded-xl px-3 lg:px-5 py-3 shadow-md">
                    <summary className="cursor-pointer font-bold">Personas vistas en una cochera vacía: {dia.avisos.length}</summary>
                    <p className="mt-2 text-stone-600 text-base">No se cuentan como turno.</p>
                    <ul className="mt-2 grid grid-cols-2 lg:grid-cols-4 gap-x-4 gap-y-1 font-bold">
                      {dia.avisos.map((a) => (
                        <li key={`${a.habitacion}-${a.inicio}`}>
                          {a.conFoto ? (
                            <button type="button" className="py-2 font-bold text-[#1D4ED8] underline" onClick={() => setFoto([fotoAviso(a)])}>
                              Hab. {dosCifras(a.habitacion)} · {hora(a.inicio)} hs
                            </button>
                          ) : <span className="block py-2">Hab. {dosCifras(a.habitacion)} · {hora(a.inicio)} hs</span>}
                        </li>
                      ))}
                    </ul>
                  </details>
                )}
              </div>
            )}
          </>
        )}
      </div>

      {foto && <VisorFotos fotos={foto} onCerrar={() => setFoto(null)} />}
    </div>
  );
};

interface TurnoPlanillaProps {
  nombre: string;
  horario: string;
  actual: boolean;
  filas: Estadia[];
  ocupadas: number;
  entradas?: Entradas | null;
  rooms: RoomDTO[];
  onFoto: (fotos: Foto[]) => void;
}

const TurnoPlanilla: React.FC<TurnoPlanillaProps> = ({ nombre, horario, actual, filas, ocupadas, entradas, rooms, onFoto }) => {
  const categoria = (e: Estadia) => rooms.find((r) => r.id === e.habitacion)?.categoria;
  const celda = 'py-5 px-5 border-r border-[#DDD5BE] align-middle';
  return (
    <section className={`bg-white border-2 rounded-xl overflow-hidden shadow-md ${actual ? 'border-[#C9A227] ring-4 ring-[#C9A227]/20' : 'border-[#DDD5BE]'}`}>
      <div className={`px-3 lg:px-5 py-2.5 lg:py-4 border-b-2 flex items-center justify-between gap-3 ${
        actual ? 'bg-[#2B2822] text-[#F1ECE0] border-[#C9A227]' : 'bg-[#F3EEDF] text-[#22201A] border-[#DDD5BE]'
      }`}>
        <h2 className="font-black tracking-tight text-xl lg:text-3xl">
          {nombre} <span className="block lg:inline font-bold opacity-80 text-sm lg:text-lg">{horario}</span>
        </h2>
        <div className="flex flex-col-reverse lg:flex-row lg:items-center lg:gap-5 text-right">
          <span className="font-bold lg:font-black text-sm lg:text-2xl">{filas.length} {filas.length === 1 ? 'movimiento' : 'movimientos'}</span>
          <span className={`font-black text-2xl lg:text-4xl ${actual ? 'text-[#60A5FA]' : 'text-[#1D4ED8]'}`}>{precio(suma(filas))}</span>
        </div>
      </div>
      {entradas && <ControlEntrada entradas={entradas} ocupadas={ocupadas} />}
      {filas.length === 0 ? (
        <p className="p-4 lg:p-8 text-center bg-[#FAF9F5] font-bold text-stone-600">Sin movimientos en este turno.</p>
      ) : (
        <>
          <ul className="lg:hidden divide-y divide-[#DDD5BE]">
            {filas.map((e) => <FilaCelular key={e.id} e={e} categoria={categoria(e)} onFoto={onFoto} />)}
          </ul>
          <div className="hidden lg:block overflow-x-auto" tabIndex={0} role="region" aria-label={`Registro de cámaras del ${nombre}`}>
            <table className="w-full border-collapse text-left">
              <thead>
                <tr className="bg-[#ECE6D5] text-[#26241C] border-b-2 border-[#CFC7AD] font-black uppercase tracking-wider text-sm md:text-base">
                  {['1. Habitación', '2. Hora Entrada', '3. Hora Salida', '4. Vehículo', '5. Fotos'].map((t) => (
                    <th key={t} className="py-3.5 px-4 border-r border-[#DDD5BE]">{t}</th>
                  ))}
                  <th className="py-3.5 px-4 text-right">6. Total</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#DDD5BE]">
                {filas.map((e) => {
                  const min = minutos(e);
                  const turnos = cantidadTurnos(minutosVistos(e));
                  const numero = dosCifras(e.habitacion);
                  return (
                    <tr key={e.id} className={e.fin ? 'bg-white' : 'bg-amber-50/80'}>
                      <td className={celda}>
                        <span className="font-black text-2xl md:text-3xl whitespace-nowrap">Hab. {numero}</span>{' '}
                        <span className="font-bold uppercase tracking-wider px-2 py-0.5 rounded bg-stone-200 text-stone-700 text-sm">
                          {categoria(e)}
                        </span>
                      </td>
                      <td className={`${celda} whitespace-nowrap`}>
                        <span className="font-black text-xl md:text-2xl">{hora(e.inicio)} hs</span>
                        {e.inicioIncierto && <span className="block text-stone-500 text-sm">aproximada</span>}
                        {turnoDe(e.inicio).nombre !== nombre && <span className="block text-stone-500 text-sm">{turnoDe(e.inicio).nombre}</span>}
                      </td>
                      <td className={`${celda} whitespace-nowrap`}>
                        {e.fin ? (
                          <>
                            <span className="font-black text-xl md:text-2xl">{hora(e.fin)} hs</span>
                            <span className="block text-stone-500 text-sm">
                              {e.finIncierto && 'aproximada · '}Duró {duracion(min)} ({turnos} {turnos === 1 ? 'turno' : 'turnos'})
                            </span>
                          </>
                        ) : (
                          <>
                            <span className="inline-block px-3 py-1 rounded-md font-black bg-emerald-100 text-emerald-800 border border-emerald-300 text-base md:text-lg">En curso</span>
                            <span className="block text-stone-500 text-sm">Hace {duracion(min)}</span>
                          </>
                        )}
                        {aRevisar(e) && (
                          <span className="block whitespace-normal font-bold text-[#8A5A00] text-sm">
                            A revisar: {duracion(e.minutosSinImagen!)} sin imagen. Ese tiempo no se cobra.
                          </span>
                        )}
                      </td>
                      <td className={`${celda} whitespace-nowrap`}>
                        {e.vehiculo ? (
                          <span className="inline-flex items-center gap-2 font-bold">
                            <VehicleIcon type={e.vehiculo === 'moto' ? 'MOTO' : 'AUTO'} size={22} />
                            {e.vehiculo === 'moto' ? 'Moto' : 'Auto'}
                          </span>
                        ) : <span className="text-stone-600 italic text-base">No se vio</span>}
                      </td>
                      <td className={celda}>
                        {e.fotos.length === 0 ? <span className="text-stone-600 italic text-base">Sin fotos</span> : (
                          <div className="flex gap-2">
                            {e.fotos.map((cual) => (
                              <button key={cual} type="button" className="estela-pill-btn" onClick={() => onFoto([fotoDe(e, cual)])}>
                                {cual === 'inicio' ? 'Entrada' : 'Salida'}
                              </button>
                            ))}
                          </div>
                        )}
                      </td>
                      <td className="py-5 px-5 text-right align-middle whitespace-nowrap font-black text-[#1E3A22] text-2xl md:text-3xl">{precio(total(e))}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
};

/** Una estadía en dos renglones, para que entre en el ancho del celular. Al tocarla se ven sus fotos. */
const FilaCelular: React.FC<{ e: Estadia; categoria?: string; onFoto: (fotos: Foto[]) => void }> = ({ e, categoria, onFoto }) => {
  const turnos = cantidadTurnos(minutosVistos(e));
  const contenido = (
    <>
      <span className="w-[4.6rem] shrink-0">
        <span className="block font-black text-2xl leading-tight"><span className="sr-only">Habitación </span>{dosCifras(e.habitacion)}</span>
        <span className="block font-bold text-sm text-stone-600 capitalize">{categoria?.toLowerCase()}</span>
      </span>
      <span className="flex-1 min-w-0">
        <span className="block font-black text-lg leading-tight">
          {e.inicioIncierto && '≈'}{hora(e.inicio)} a {e.fin ? `${e.finIncierto ? '≈' : ''}${hora(e.fin)}` : <span className="text-emerald-800">ahora</span>}
        </span>
        <span className="block text-sm text-stone-600">
          {duracion(minutos(e))} · {plural(turnos, 'turno', 'turnos')}
        </span>
        {aRevisar(e) && (
          <span className="block font-bold text-sm text-[#8A5A00]">A revisar: {duracion(e.minutosSinImagen!)} sin imagen, no se cobran</span>
        )}
      </span>
      <span className="shrink-0 text-right">
        <span className="block font-black text-lg leading-tight text-[#1E3A22]">{precio(total(e))}</span>
        {e.fotos.length > 0 && <span className="block text-sm font-bold text-[#1D4ED8] underline">Ver fotos</span>}
      </span>
    </>
  );
  const clase = `flex w-full items-center gap-2 px-3 py-2.5 text-left ${e.fin ? 'bg-white' : 'bg-amber-50'}`;
  return (
    <li>
      {e.fotos.length === 0 ? <div className={clase}>{contenido}</div>
        : <button type="button" className={clase} onClick={() => onFoto(e.fotos.map((cual) => fotoDe(e, cual)))}>{contenido}</button>}
    </li>
  );
};

const dosCifras = (n: number) => String(n).padStart(2, '0');

const fotoDe = (e: Estadia, cual: CuandoFoto): Foto => ({
  url: `/api/estela/fotos/${e.id}/${cual}`,
  titulo: `Hab. ${dosCifras(e.habitacion)} · ${cual === 'inicio' ? `Entrada ${hora(e.inicio)}` : `Salida ${hora(e.fin ?? e.inicio)}`} hs`,
});

const fotoAviso = (a: RegistroDelDia['avisos'][number]): Foto => ({
  url: `/api/estela/fotos/${a.id}/aviso`,
  titulo: `Hab. ${dosCifras(a.habitacion)} · Persona ${hora(a.inicio)} hs`,
});

const plural = (n: number, uno: string, varios: string) => `${n} ${n === 1 ? uno : varios}`;

const detalle = (pasos: { vehiculo: 'auto' | 'moto' }[]) => {
  const motos = pasos.filter((p) => p.vehiculo === 'moto').length;
  return pasos.length > 0 ? ` (${plural(pasos.length - motos, 'auto', 'autos')} y ${plural(motos, 'moto', 'motos')})` : '';
};

/** Cuántos vehículos entraron y salieron en el turno. Solo informa: no los compara con las habitaciones. */
const ControlEntrada: React.FC<{ entradas: Entradas; ocupadas: number }> = ({ entradas, ocupadas }) => {
  const { pasos, salidas } = entradas;
  return (
    <div className="px-3 lg:px-5 py-2 lg:py-4 border-b-2 border-[#DDD5BE] bg-[#FAF6EC] text-base lg:text-xl">
      <p className="lg:hidden font-bold">
        Entraron {pasos.length}{salidas && <> · Salieron {salidas.length}</>} · Ocupadas {ocupadas}
      </p>
      <p className="hidden lg:block font-black">
        {pasos.length === 1 ? 'Entró' : 'Entraron'} {plural(pasos.length, 'vehículo', 'vehículos')}{detalle(pasos)}
        {' · '}Habitaciones ocupadas: {ocupadas}
      </p>
      {salidas && (
        <p className="hidden lg:block font-black">
          {salidas.length === 1 ? 'Salió' : 'Salieron'} {plural(salidas.length, 'vehículo', 'vehículos')}{detalle(salidas)}
        </p>
      )}
    </div>
  );
};

const IngresoClave: React.FC<{ onIngreso: () => void }> = ({ onIngreso }) => {
  const [clave, setClave] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [enviando, setEnviando] = useState(false);

  const ingresar = async (e: React.FormEvent) => {
    e.preventDefault();
    setEnviando(true);
    setError(null);
    try {
      const res = await fetch('/api/estela/sesion', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ clave }),
      });
      if (res.ok) return onIngreso();
      setError((await res.json()).error);
    } catch {
      setError('No hay conexión. Probá de nuevo.');
    }
    setEnviando(false);
  };

  return (
    <form className="camaras-clave" onSubmit={ingresar}>
      <label htmlFor="camaras-clave">Ingresá tu clave para ver esta sección</label>
      <input
        id="camaras-clave"
        type="password"
        autoComplete="current-password"
        className="estela-date-input"
        value={clave}
        onChange={(e) => setClave(e.target.value)}
        required
      />
      {error && <p role="alert">{error}</p>}
      <button type="submit" className="estela-planilla-link" disabled={enviando}>
        {enviando ? 'Ingresando…' : 'Ingresar'}
      </button>
    </form>
  );
};

const VisorFotos: React.FC<{ fotos: Foto[]; onCerrar: () => void }> = ({ fotos, onCerrar }) => {
  useEffect(() => {
    const tecla = (e: KeyboardEvent) => e.key === 'Escape' && onCerrar();
    window.addEventListener('keydown', tecla);
    return () => window.removeEventListener('keydown', tecla);
  }, [onCerrar]);

  return (
    <div className="camaras-visor" role="dialog" aria-modal="true" aria-label="Fotos de la cochera" onClick={onCerrar}>
      <div onClick={(e) => e.stopPropagation()}>
        {fotos.map((f) => <FotoConTitulo key={f.url} {...f} chica={fotos.length > 1} />)}
        <button type="button" className="estela-planilla-link" onClick={onCerrar} autoFocus>Cerrar</button>
      </div>
    </div>
  );
};

const FotoConTitulo: React.FC<Foto & { chica: boolean }> = ({ url, titulo, chica }) => {
  const [fallo, setFallo] = useState(false);
  return (
    <>
      <h2>{titulo}</h2>
      {fallo ? <p>La foto no está disponible. Se borran a los 15 días.</p>
        : <img className={chica ? 'chica' : undefined} src={url} alt={titulo} onError={() => setFallo(true)} />}
    </>
  );
};
