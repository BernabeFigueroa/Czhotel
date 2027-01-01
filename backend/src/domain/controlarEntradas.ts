const MIN = 60_000;
/** Lo que puede tardar un vehículo desde la entrada hasta que se ve ocupada la cochera. */
export const DEMORA_MAX_MIN = 15;
/** Margen por si la cochera se ve ocupada un momento antes de la hora anotada en la entrada. */
const ANTES_MIN = 2;
/** La cámara confirma recién a los 5 minutos: hasta entonces la estadía todavía puede llegar. */
const CONFIRMACION_MIN = 8;

export interface PasoEntrada {
  id: string;
  momento: Date;
  vehiculo: string;
}

export interface EstadiaVista {
  id: string;
  habitacion: number;
  inicio: Date;
  inicioIncierto: boolean;
}

export type ResultadoPaso =
  | 'ocupo'
  | 'a_revisar'
  | 'en_curso' // entró recién, todavía puede ocupar una habitación
  | 'sin_imagen'; // alguna cámara de cocheras no tenía imagen: no se puede controlar

export interface PasoControlado extends PasoEntrada {
  resultado: ResultadoPaso;
}

export interface ControlEntradas {
  pasos: PasoControlado[];
  /** Estadías que empezaron sin que se viera entrar un vehículo. */
  sinVehiculo: { habitacion: number; inicio: Date }[];
  /** Los que salieron. Null si la salida no se cuenta. */
  salidas: PasoEntrada[] | null;
}

type TuvoImagen = (desde: Date, hasta: Date) => boolean;

/**
 * Junta cada vehículo que entró con una habitación que se ocupó enseguida después.
 * No se sabe a cuál fue cada uno: solo importa cuántos quedan sin pareja.
 * Recorriendo ambos por hora y tomando siempre el primero posible queda sin pareja la menor cantidad.
 */
export function controlarEntradas(
  pasos: PasoEntrada[], estadias: EstadiaVista[], cocherasConImagen: TuvoImagen, entradaConImagen: TuvoImagen, ahora: Date,
): Omit<ControlEntradas, 'salidas'> {
  const enOrden = [...pasos].sort((a, b) => a.momento.getTime() - b.momento.getTime());
  const libres = [...enOrden];
  const ocuparon = new Set<string>();
  const sinVehiculo: ControlEntradas['sinVehiculo'] = [];

  for (const e of [...estadias].sort((a, b) => a.inicio.getTime() - b.inicio.getTime())) {
    const inicio = e.inicio.getTime();
    const desde = inicio - DEMORA_MAX_MIN * MIN, hasta = inicio + ANTES_MIN * MIN;
    const i = libres.findIndex((p) => p.momento.getTime() >= desde && p.momento.getTime() <= hasta);
    if (i >= 0) {
      ocuparon.add(libres[i].id);
      libres.splice(i, 1);
    } else if (!e.inicioIncierto && entradaConImagen(new Date(desde), new Date(inicio))) {
      sinVehiculo.push({ habitacion: e.habitacion, inicio: e.inicio });
    }
  }

  return {
    pasos: enOrden.map((p): PasoControlado => {
      if (ocuparon.has(p.id)) return { ...p, resultado: 'ocupo' };
      const limite = new Date(p.momento.getTime() + DEMORA_MAX_MIN * MIN);
      if (ahora.getTime() < limite.getTime() + CONFIRMACION_MIN * MIN) return { ...p, resultado: 'en_curso' };
      return { ...p, resultado: cocherasConImagen(p.momento, limite) ? 'a_revisar' : 'sin_imagen' };
    }),
    sinVehiculo,
  };
}
