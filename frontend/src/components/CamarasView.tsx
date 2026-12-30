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
}

interface EstadoCamara {
  id: string;
  habitaciones: number[];
  estado: 'funciona' | 'sin_imagen' | 'sin_conexion';
  desde: string | null;
  llevaRegistroDe: number[];
}

interface RegistroDelDia {
  fecha: string;
  camaras: EstadoCamara[];
  estadias: Estadia[];
  avisos: { habitacion: number; inicio: string; fin: string }[];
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

// Todo uso es un turno; desde 160 min son 2 y después uno más cada 120, como en la planilla.
const cantidadTurnos = (min: number) => (min < 160 ? 1 : 2 + Math.floor((min - 160) / 120));

function duracion(min: number): string {
  const h = Math.floor(min / 60);
  if (h === 0) return `${min} min`;
  return min % 60 === 0 ? `${h} hs` : `${h} hs ${min % 60} min`;
}

const total = (e: Estadia) => e.precioBase * cantidadTurnos(minutos(e));
const suma = (lista: Estadia[]) => lista.reduce((n, e) => n + total(e), 0);

function diaAnterior(fecha: string): string {
  const d = new Date(`${fecha}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() - 1);
  return d.toISOString().slice(0, 10);
}

function textoCamara(c: EstadoCamara): string {
  const desde = c.desde ? ` desde el ${formatoDia.format(new Date(c.desde))} a las ${hora(c.desde)}` : '';
  const problema = c.estado === 'sin_conexion' ? 'no manda datos' : 'no tiene imagen';
  return `La cámara de las habitaciones ${c.habitaciones.join(', ')} ${problema}${desde}. Mientras tanto no registra turnos nuevos.`;
}

export const CamarasView: React.FC<CamarasViewProps> = ({
  rooms, selectedDate, todayDate, onSelectDate, onSwitchToMainView, onSwitchToPlanilla,
}) => {
  const [estado, setEstado] = useState<'cargando' | 'clave' | 'listo' | 'inactivo'>('cargando');
  const [datos, setDatos] = useState<RegistroDelDia | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [foto, setFoto] = useState<{ url: string; titulo: string } | null>(null);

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
  const ayer = diaAnterior(todayDate);
  const minutoActual = minutoDelDia(new Date().toISOString());
  const botonBarra = 'px-4 py-2.5 font-black rounded-xl text-base md:text-xl border-2 border-[#C9A227] text-[#F1ECE0] hover:bg-[#33302A]';

  return (
    <div data-font-size="grande" data-mobile-layout="horizontal" className="planilla-wrapper min-h-screen bg-[#FBF9F2] text-[#22201A] pb-12 text-xl">
      <header className="planilla-header sticky top-0 z-30 bg-[#2B2822] text-[#F1ECE0] border-b-4 border-[#C9A227] px-4 py-3.5 shadow-md">
        <div className="max-w-7xl mx-auto flex flex-wrap items-center justify-between gap-3">
          <h1 className="font-black text-xl md:text-3xl text-white tracking-wide">Registro de las cámaras</h1>
          <nav className="flex flex-wrap gap-2">
            <button type="button" className={botonBarra} onClick={onSwitchToMainView}>Ver habitaciones</button>
            <button type="button" className={botonBarra} onClick={onSwitchToPlanilla}>Planilla</button>
            {estado === 'listo' && <button type="button" className={botonBarra} onClick={() => void salir()}>Cerrar sesión</button>}
          </nav>
        </div>
      </header>

      <div className="max-w-7xl mx-auto px-3 md:px-6 pt-5">
        {estado === 'inactivo' && <p className="estela-historical-notice">Esta sección todavía no está activada.</p>}
        {estado === 'clave' && <IngresoClave onIngreso={() => { setEstado('cargando'); void cargar(); }} />}
        {error && <p className="camaras-alerta" role="alert">{error}</p>}
        {estado === 'cargando' && !error && <p>Cargando…</p>}

        {estado === 'listo' && (
          <>
            {datos?.camaras.length === 0 && (
              <p className="camaras-alerta" role="alert">Las cámaras todavía no mandaron ningún dato.</p>
            )}
            {datos?.camaras.filter((c) => c.estado !== 'funciona').map((c) => (
              <p key={c.id} className="camaras-alerta" role="alert">{textoCamara(c)}</p>
            ))}
            {!!datos?.camaras.length && datos.camaras.every((c) => c.estado === 'funciona') && (
              <p className="camaras-bien">Las cámaras funcionan bien.</p>
            )}

            <div className="bg-white border-2 border-[#DDD5BE] rounded-xl p-4 shadow-sm mb-6 flex flex-wrap items-center justify-between gap-4">
              <div className="planilla-date-controls flex items-center gap-2 flex-wrap">
                <label htmlFor="camaras-fecha" className="font-bold text-stone-700 mr-1 text-lg md:text-xl">Fecha:</label>
                {[[todayDate, 'Hoy'], [ayer, 'Ayer']].map(([fecha, texto]) => (
                  <button
                    key={texto}
                    type="button"
                    onClick={() => onSelectDate(fecha)}
                    className={`px-4 py-2 font-black rounded-lg border text-base md:text-lg ${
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
                  className="px-3 py-2 border-2 border-stone-300 rounded-lg font-bold text-stone-800 bg-white text-base md:text-lg"
                />
              </div>
              <div className="planilla-daily-total bg-[#FAF6EC] border-2 border-[#C9A227] rounded-xl px-5 py-3 flex items-center gap-5 shadow-sm">
                <div>
                  <span className="block uppercase tracking-wider font-extrabold text-[#6B6552] text-xs md:text-sm">Total según cámaras</span>
                  <span className="font-black text-[#1E3A22] text-3xl md:text-4xl">{dia ? precio(suma(dia.estadias)) : '…'}</span>
                </div>
                <div className="border-l-2 border-[#DDD5BE] pl-5">
                  <span className="block uppercase tracking-wider font-extrabold text-[#6B6552] text-xs md:text-sm">Movimientos</span>
                  <span className="font-black text-[#26241C] text-2xl md:text-3xl">{dia ? dia.estadias.length : '…'}</span>
                </div>
              </div>
            </div>

            {!dia ? <p>Cargando…</p> : (
              <div className="space-y-8">
                {TURNOS.map((turno) => (
                  <TurnoPlanilla
                    key={turno.nombre}
                    nombre={turno.nombre}
                    horario={turno.horario}
                    actual={selectedDate === todayDate && turno.incluye(minutoActual)}
                    filas={dia.estadias.filter((e) => turno.incluye(minutoDelDia(e.inicio)))}
                    rooms={rooms}
                    onFoto={setFoto}
                  />
                ))}
                {dia.avisos.length > 0 && (
                  <section className="bg-white border-2 border-[#DDD5BE] rounded-xl p-5 shadow-md">
                    <h2 className="font-black text-2xl">Personas vistas en una cochera vacía</h2>
                    <p className="text-stone-600 text-base">No se cuentan como turno.</p>
                    <ul className="mt-3 space-y-1 font-bold">
                      {dia.avisos.map((a) => (
                        <li key={`${a.habitacion}-${a.inicio}`}>Hab. {String(a.habitacion).padStart(2, '0')} · {hora(a.inicio)} hs</li>
                      ))}
                    </ul>
                  </section>
                )}
              </div>
            )}
          </>
        )}
      </div>

      {foto && <VisorFoto {...foto} onCerrar={() => setFoto(null)} />}
    </div>
  );
};

interface TurnoPlanillaProps {
  nombre: string;
  horario: string;
  actual: boolean;
  filas: Estadia[];
  rooms: RoomDTO[];
  onFoto: (foto: { url: string; titulo: string }) => void;
}

const TurnoPlanilla: React.FC<TurnoPlanillaProps> = ({ nombre, horario, actual, filas, rooms, onFoto }) => {
  const celda = 'py-5 px-5 border-r border-[#DDD5BE] align-middle';
  return (
    <section className={`bg-white border-2 rounded-xl overflow-hidden shadow-md ${actual ? 'border-[#C9A227] ring-4 ring-[#C9A227]/20' : 'border-[#DDD5BE]'}`}>
      <div className={`px-5 py-4 border-b-2 flex flex-wrap items-center justify-between gap-3 ${
        actual ? 'bg-[#2B2822] text-[#F1ECE0] border-[#C9A227]' : 'bg-[#F3EEDF] text-[#22201A] border-[#DDD5BE]'
      }`}>
        <h2 className="font-black tracking-tight text-2xl md:text-3xl">
          {nombre} <span className="font-bold opacity-80 text-base md:text-lg">({horario})</span>
        </h2>
        <div className="planilla-shift-total flex items-center gap-5 text-right">
          <span className="font-black text-xl md:text-2xl">{filas.length} {filas.length === 1 ? 'movimiento' : 'movimientos'}</span>
          <span className={`font-black text-2xl md:text-4xl ${actual ? 'text-[#60A5FA]' : 'text-[#1D4ED8]'}`}>{precio(suma(filas))}</span>
        </div>
      </div>
      {filas.length === 0 ? (
        <p className="p-8 text-center bg-[#FAF9F5] font-bold text-stone-600">Las cámaras no registraron movimientos en este turno.</p>
      ) : (
        <div className="planilla-table-scroll overflow-x-auto" tabIndex={0} role="region" aria-label={`Registro de cámaras del ${nombre}`}>
          <table className="planilla-table w-full border-collapse text-left">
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
                const turnos = cantidadTurnos(min);
                const numero = String(e.habitacion).padStart(2, '0');
                return (
                  <tr key={e.id} className={e.fin ? 'bg-white' : 'bg-amber-50/80'}>
                    <td className={celda}>
                      <span className="font-black text-2xl md:text-3xl whitespace-nowrap">Hab. {numero}</span>{' '}
                      <span className="font-bold uppercase tracking-wider px-2 py-0.5 rounded bg-stone-200 text-stone-700 text-sm">
                        {rooms.find((r) => r.id === e.habitacion)?.categoria}
                      </span>
                    </td>
                    <td className={`${celda} whitespace-nowrap`}>
                      <span className="font-black text-xl md:text-2xl">{hora(e.inicio)} hs</span>
                      {e.inicioIncierto && <span className="block text-stone-500 text-sm">aproximada</span>}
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
                            <button
                              key={cual}
                              type="button"
                              className="estela-pill-btn"
                              onClick={() => onFoto({
                                url: `/api/estela/fotos/${e.id}/${cual}`,
                                titulo: `Hab. ${numero} · ${cual === 'inicio' ? `Entrada ${hora(e.inicio)}` : `Salida ${hora(e.fin ?? e.inicio)}`} hs`,
                              })}
                            >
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
      )}
    </section>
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

const VisorFoto: React.FC<{ url: string; titulo: string; onCerrar: () => void }> = ({ url, titulo, onCerrar }) => {
  const [fallo, setFallo] = useState(false);
  useEffect(() => {
    const tecla = (e: KeyboardEvent) => e.key === 'Escape' && onCerrar();
    window.addEventListener('keydown', tecla);
    return () => window.removeEventListener('keydown', tecla);
  }, [onCerrar]);

  return (
    <div className="camaras-visor" role="dialog" aria-modal="true" aria-label={titulo} onClick={onCerrar}>
      <div onClick={(e) => e.stopPropagation()}>
        <h2>{titulo}</h2>
        {fallo ? <p>La foto no está disponible. Se borran a los 15 días.</p>
          : <img src={url} alt={titulo} onError={() => setFallo(true)} />}
        <button type="button" className="estela-planilla-link" onClick={onCerrar} autoFocus>Cerrar</button>
      </div>
    </div>
  );
};
