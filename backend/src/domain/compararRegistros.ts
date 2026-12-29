import { Shift, ShiftType } from './entities/Shift';

const MIN = 60_000;
export const TOLERANCIA_MIN = 15;

export type Resultado =
  | 'coincide'
  | 'detectada_sin_registrar'
  | 'registrada_sin_detectar'
  | 'horario_distinto'
  | 'revisar' // no coincide, pero la hora de la cámara es aproximada
  | 'sin_imagen' // la cámara no vio ese período: no se puede comparar
  | 'en_curso' // empezó recién, todavía pueden registrarla
  | 'registro_camara'; // la cámara lleva el registro: no hay con qué comparar

export interface Detectada {
  id: string;
  habitacion: number;
  inicio: Date;
  inicioIncierto: boolean;
  fin: Date | null;
  finIncierto: boolean;
  precioBase: number;
  registraCamara: boolean;
}

export interface Registrada {
  habitacion: number;
  inicio: Date;
  fin: Date | null;
  tipo: ShiftType;
}

export interface Comparacion<D extends Detectada = Detectada> {
  habitacion: number;
  inicio: Date;
  resultado: Resultado;
  detectadas: D[];
  registradas: Registrada[];
  montoARevisar: number;
}

/** Junta lo que vio la cámara con lo que registró el switch, por habitación y horario. */
export function compararRegistros<D extends Detectada>(
  detectadas: D[],
  registradas: Registrada[],
  tuvoImagen: (habitacion: number, desde: Date, hasta: Date) => boolean,
  ahora: Date,
): Comparacion<D>[] {
  const fin = (x: { fin: Date | null }) => (x.fin ?? ahora).getTime();
  const cerca = (a: number, b: number) => Math.abs(a - b) <= TOLERANCIA_MIN * MIN;
  const mismoHorario = (d: D, r: Registrada) =>
    cerca(d.inicio.getTime(), r.inicio.getTime()) && cerca(fin(d), fin(r));
  const corresponde = (d: D, r: Registrada) => {
    if (d.habitacion !== r.habitacion) return false;
    const comun = Math.min(fin(d), fin(r)) - Math.max(d.inicio.getTime(), r.inicio.getTime());
    const corta = Math.min(fin(d) - d.inicio.getTime(), fin(r) - r.inicio.getTime());
    // Que se toquen apenas (salió uno, entró otro) no alcanza para ser el mismo uso.
    return mismoHorario(d, r) || (comun > 0 && comun >= corta / 2);
  };

  const grupos: { d: D[]; r: Registrada[] }[] = [];
  const comparables = detectadas.filter((d) => !d.registraCamara);
  const libres = new Set(registradas);
  const pendientes = new Set(comparables);
  for (const primera of comparables) {
    if (!pendientes.delete(primera)) continue;
    const grupo = { d: [primera], r: [] as Registrada[] };
    // Un turno puede tapar dos estadías, y una estadía puede tener dos turnos.
    for (let sigue = true; sigue;) {
      sigue = false;
      for (const r of [...libres]) {
        if (grupo.d.some((d) => corresponde(d, r))) { libres.delete(r); grupo.r.push(r); sigue = true; }
      }
      for (const d of [...pendientes]) {
        if (grupo.r.some((r) => corresponde(d, r))) { pendientes.delete(d); grupo.d.push(d); sigue = true; }
      }
    }
    grupos.push(grupo);
  }
  for (const r of libres) if (r.tipo === 'TURNO') grupos.push({ d: [], r: [r] });

  const turnos = (x: { inicio: Date; fin: Date | null }) =>
    Math.max(1, Shift.calculateTurnosCount(Shift.calculateDurationMinutes(x.inicio, x.fin ?? ahora)));

  const filas = grupos.map(({ d, r }): Comparacion<D> => {
    const reciente = [...d, ...r].every((x) => ahora.getTime() - x.inicio.getTime() < TOLERANCIA_MIN * MIN);
    const vistos = d.reduce((n, x) => n + turnos(x), 0);
    const cobrados = r.reduce((n, x) => n + (x.tipo === 'TURNO' ? turnos(x) : 0), 0);
    let resultado: Resultado;
    if (r.length === 0) resultado = reciente ? 'en_curso' : 'detectada_sin_registrar';
    else if (d.length === 0) {
      if (reciente) resultado = 'en_curso';
      else resultado = tuvoImagen(r[0].habitacion, r[0].inicio, r[0].fin ?? ahora) ? 'registrada_sin_detectar' : 'sin_imagen';
    } else if (cobrados === 0) resultado = 'detectada_sin_registrar'; // el switch la tomó como limpieza
    else if (d.length === 1 && r.length === 1 && mismoHorario(d[0], r[0])) resultado = 'coincide';
    else resultado = d.some((x) => x.inicioIncierto || x.finIncierto) ? 'revisar' : 'horario_distinto';

    const sinDiferencia = resultado === 'en_curso' || resultado === 'coincide' || d.length === 0;
    return {
      habitacion: (d[0] ?? r[0]).habitacion,
      inicio: new Date(Math.min(...[...d, ...r].map((x) => x.inicio.getTime()))),
      resultado,
      detectadas: d.sort((a, b) => a.inicio.getTime() - b.inicio.getTime()),
      registradas: r.sort((a, b) => a.inicio.getTime() - b.inicio.getTime()),
      montoARevisar: sinDiferencia ? 0 : Math.max(0, vistos - cobrados) * d[0].precioBase,
    };
  });

  for (const d of detectadas) {
    if (d.registraCamara) {
      filas.push({
        habitacion: d.habitacion, inicio: d.inicio, resultado: 'registro_camara',
        detectadas: [d], registradas: [], montoARevisar: 0,
      });
    }
  }
  return filas.sort((a, b) => b.inicio.getTime() - a.inicio.getTime());
}
