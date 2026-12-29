import React, { useCallback, useEffect, useState } from 'react';

type Resultado =
  | 'coincide' | 'detectada_sin_registrar' | 'registrada_sin_detectar' | 'horario_distinto'
  | 'revisar' | 'sin_imagen' | 'en_curso' | 'registro_camara';
type CuandoFoto = 'inicio' | 'fin';

interface Detectada {
  id: string;
  inicio: string;
  inicioIncierto: boolean;
  fin: string | null;
  finIncierto: boolean;
  vehiculo: 'auto' | 'moto' | null;
  fotos: CuandoFoto[];
}

interface Comparacion {
  habitacion: number;
  inicio: string;
  resultado: Resultado;
  detectadas: Detectada[];
  registradas: { inicio: string; fin: string | null; tipo: 'TURNO' | 'LIMPIEZA' }[];
  montoARevisar: number;
}

interface EstadoCamara {
  id: string;
  habitaciones: number[];
  estado: 'funciona' | 'sin_imagen' | 'sin_conexion';
  desde: string | null;
  llevaRegistroDe: number[];
}

interface ControlDelDia {
  fecha: string;
  camaras: EstadoCamara[];
  comparaciones: Comparacion[];
  avisos: { habitacion: number; inicio: string; fin: string }[];
}

interface CamarasViewProps {
  selectedDate: string;
  todayDate: string;
  onSelectDate: (date: string) => void;
  onSwitchToMainView: () => void;
}

const RESULTADOS: Record<Resultado, { titulo: string; tono: 'revisar' | 'bien' | 'neutro' }> = {
  detectada_sin_registrar: { titulo: 'A revisar: la cámara la vio y no está registrada', tono: 'revisar' },
  registrada_sin_detectar: { titulo: 'A revisar: está registrada y la cámara no la vio', tono: 'revisar' },
  horario_distinto: { titulo: 'A revisar: el horario es distinto', tono: 'revisar' },
  revisar: { titulo: 'A revisar: no coincide y la hora de la cámara es aproximada', tono: 'revisar' },
  coincide: { titulo: 'Coincide', tono: 'bien' },
  registro_camara: { titulo: 'Registrada por la cámara', tono: 'bien' },
  en_curso: { titulo: 'Recién empieza', tono: 'neutro' },
  sin_imagen: { titulo: 'No se puede comparar: la cámara no tenía imagen', tono: 'neutro' },
};

const REFRESCO_MS = 60_000;

const formatoHora = new Intl.DateTimeFormat('es-AR', {
  hour: '2-digit', minute: '2-digit', hour12: false, timeZone: 'America/Argentina/Buenos_Aires',
});
const formatoDia = new Intl.DateTimeFormat('es-AR', {
  day: '2-digit', month: '2-digit', timeZone: 'America/Argentina/Buenos_Aires',
});
const hora = (iso: string) => formatoHora.format(new Date(iso));
const precio = (n: number) => '$' + Math.round(n).toLocaleString('es-AR');

function rango(inicio: string, fin: string | null, inicioAprox = false, finAprox = false): string {
  const desde = `${inicioAprox ? 'aprox. ' : ''}${hora(inicio)}`;
  return fin ? `${desde} a ${finAprox ? 'aprox. ' : ''}${hora(fin)}` : `${desde}, sigue ocupada`;
}

function diaAnterior(fecha: string): string {
  const d = new Date(`${fecha}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() - 1);
  return d.toISOString().slice(0, 10);
}

function textoCamara(c: EstadoCamara): string {
  const desde = c.desde ? ` desde el ${formatoDia.format(new Date(c.desde))} a las ${hora(c.desde)}` : '';
  const problema = c.estado === 'sin_conexion' ? 'no manda datos' : 'no tiene imagen';
  const registro = c.llevaRegistroDe.length > 0
    ? ` No se están registrando turnos en: ${c.llevaRegistroDe.join(', ')}.`
    : '';
  return `La cámara de las habitaciones ${c.habitaciones.join(', ')} ${problema}${desde}.${registro}`;
}

export const CamarasView: React.FC<CamarasViewProps> = ({
  selectedDate, todayDate, onSelectDate, onSwitchToMainView,
}) => {
  const [estado, setEstado] = useState<'cargando' | 'clave' | 'listo' | 'inactivo'>('cargando');
  const [datos, setDatos] = useState<ControlDelDia | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [soloRevisar, setSoloRevisar] = useState(true);
  const [foto, setFoto] = useState<{ url: string; titulo: string } | null>(null);

  const cargar = useCallback(async (senal?: AbortSignal) => {
    try {
      const res = await fetch(`/api/estela/camaras?fecha=${selectedDate}`, { signal: senal });
      if (res.status === 401) return setEstado('clave');
      if (res.status === 404) return setEstado('inactivo');
      if (!res.ok) throw new Error();
      setDatos(await res.json());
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
  const aRevisar = dia?.comparaciones.filter((c) => RESULTADOS[c.resultado].tono === 'revisar') ?? [];
  const monto = aRevisar.reduce((suma, c) => suma + c.montoARevisar, 0);
  const visibles = soloRevisar ? aRevisar : dia?.comparaciones ?? [];
  const ayer = diaAnterior(todayDate);

  return (
    <section className="view view-estela" data-font-size="large">
      <header className="estela-header">
        <div className="estela-header-main">
          <div>
            <h1 className="estela-title">Control por cámaras</h1>
            <div className="camaras-subtitulo">Lo que vieron las cámaras, comparado con lo registrado</div>
          </div>
          <nav className="estela-tabs">
            <button type="button" className="estela-tab-btn" onClick={onSwitchToMainView}>Volver</button>
            {estado === 'listo' && (
              <button type="button" className="estela-tab-btn" onClick={() => void salir()}>Cerrar sesión</button>
            )}
          </nav>
        </div>
      </header>

      {estado === 'inactivo' && <p className="estela-historical-notice">Esta sección todavía no está activada.</p>}
      {estado === 'clave' && <IngresoClave onIngreso={() => { setEstado('cargando'); void cargar(); }} />}
      {error && <p className="camaras-alerta" role="alert">{error}</p>}
      {estado === 'cargando' && !error && <p className="estela-date">Cargando…</p>}

      {estado === 'listo' && (
        <>
          {datos?.camaras.length === 0 && (
            <p className="camaras-alerta" role="alert">Las cámaras todavía no mandaron ningún dato.</p>
          )}
          {datos?.camaras.filter((c) => c.estado !== 'funciona').map((c) => (
            <p key={c.id} className="camaras-alerta" role="alert">{textoCamara(c)}</p>
          ))}
          {datos && datos.camaras.length > 0 && datos.camaras.every((c) => c.estado === 'funciona') && (
            <p className="camaras-bien">
              Las cámaras funcionan bien. Habitaciones: {datos.camaras.flatMap((c) => c.habitaciones).sort((a, b) => a - b).join(', ')}.
            </p>
          )}

          <div className="estela-datebar">
            <div className="estela-quick-filters">
              {[[todayDate, 'Hoy'], [ayer, 'Ayer']].map(([fecha, texto]) => (
                <button
                  key={texto}
                  type="button"
                  className={`estela-pill-btn ${selectedDate === fecha ? 'active' : ''}`}
                  onClick={() => onSelectDate(fecha)}
                >
                  {texto}
                </button>
              ))}
            </div>
            <div className="estela-picker-wrapper">
              <label htmlFor="camaras-fecha" className="estela-picker-label">Elegir fecha:</label>
              <input
                id="camaras-fecha"
                type="date"
                className="estela-date-input"
                value={selectedDate}
                onChange={(e) => e.target.value && onSelectDate(e.target.value)}
              />
            </div>
          </div>

          {!dia ? <p className="estela-date">Cargando…</p> : (
            <>
              <div className="camaras-resumen">
                <div><strong>{aRevisar.length + dia.avisos.length}</strong> a revisar</div>
                <div><strong>{precio(monto)}</strong> monto a revisar</div>
              </div>

              <div className="estela-quick-filters camaras-filtro">
                <button type="button" className={`estela-pill-btn ${soloRevisar ? 'active' : ''}`} onClick={() => setSoloRevisar(true)}>
                  A revisar
                </button>
                <button type="button" className={`estela-pill-btn ${soloRevisar ? '' : 'active'}`} onClick={() => setSoloRevisar(false)}>
                  Ver todo
                </button>
              </div>

              {visibles.length === 0 && dia.avisos.length === 0 && (
                <p className="estela-historical-notice">
                  {soloRevisar ? 'No hay nada a revisar en esta fecha.' : 'No hay estadías en esta fecha.'}
                </p>
              )}

              <div className="camaras-lista">
                {visibles.map((c) => (
                  <article
                    key={`${c.habitacion}-${c.inicio}-${c.resultado}`}
                    className={`camaras-item tono-${RESULTADOS[c.resultado].tono}`}
                  >
                    <div className="estela-card-top">
                      <div className="estela-room-num">Habitación {c.habitacion}</div>
                      {c.montoARevisar > 0 && <div className="estela-room-status">{precio(c.montoARevisar)} a revisar</div>}
                    </div>
                    <div className="camaras-resultado">{RESULTADOS[c.resultado].titulo}</div>
                    {c.detectadas.map((d) => (
                      <div key={d.id} className="estela-turn-time">
                        Cámara: {rango(d.inicio, d.fin, d.inicioIncierto, d.finIncierto)}
                        {d.vehiculo && ` · ${d.vehiculo === 'moto' ? 'Moto' : 'Auto'}`}
                        <div className="camaras-fotos">
                          {d.fotos.map((cual) => (
                            <button
                              key={cual}
                              type="button"
                              className="estela-pill-btn"
                              onClick={() => setFoto({
                                url: `/api/estela/fotos/${d.id}/${cual}`,
                                titulo: `Habitación ${c.habitacion} · ${cual === 'inicio' ? 'inicio' : 'fin'} ${hora(cual === 'inicio' ? d.inicio : d.fin ?? d.inicio)}`,
                              })}
                            >
                              Ver foto del {cual}
                            </button>
                          ))}
                        </div>
                      </div>
                    ))}
                    {c.registradas.map((r) => (
                      <div key={r.inicio} className="estela-turn-time">
                        Registrado: {rango(r.inicio, r.fin)}{r.tipo === 'LIMPIEZA' && ' (figura como limpieza)'}
                      </div>
                    ))}
                  </article>
                ))}
                {dia.avisos.map((a) => (
                  <article key={`${a.habitacion}-${a.inicio}`} className="camaras-item tono-revisar">
                    <div className="estela-room-num">Habitación {a.habitacion}</div>
                    <div className="camaras-resultado">A revisar: se vio una persona con la cochera vacía</div>
                    <div className="estela-turn-time">Cámara: {rango(a.inicio, a.fin)}</div>
                  </article>
                ))}
              </div>
            </>
          )}
        </>
      )}

      {foto && <VisorFoto {...foto} onCerrar={() => setFoto(null)} />}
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
