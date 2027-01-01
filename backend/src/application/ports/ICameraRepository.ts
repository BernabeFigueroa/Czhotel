import { Comparacion, Detectada } from '../../domain/compararRegistros';
import { ControlEntradas } from '../../domain/controlarEntradas';

export type CuandoFoto = 'inicio' | 'fin';

export interface CameraStay {
  id: string;
  version: number;
  camara: string;
  habitacion: number;
  inicio: Date;
  inicioIncierto: boolean;
  fin: Date | null;
  finIncierto: boolean;
  segundosSinImagen: number;
  vehiculo: 'auto' | 'moto' | null;
}

export interface CameraWarning {
  id: string;
  version: number;
  camara: string;
  habitacion: number;
  inicio: Date;
  fin: Date;
  estadiaId: string | null;
}

export interface CameraHeartbeat {
  id: string;
  habitaciones: number[];
  ultimaImagen: Date | null;
  /** Desde cuándo tiene imagen sin cortes. */
  imagenDesde?: Date | null;
}

export interface CameraSyncData {
  enviado: Date;
  camaras: CameraHeartbeat[];
  /** Qué se ve ahora. Solo habitaciones con imagen reciente; `desde` nulo = no ocupada. */
  estados: { habitacion: number; desde: Date | null }[];
  estadias: CameraStay[];
  avisos: CameraWarning[];
}

/** Cambio en el panel que hay que avisar a las pantallas abiertas. */
export interface CameraRoomChange {
  roomId: number;
  nombre: string;
  nuevoEstado: 'OCUPADA' | 'LIBRE';
  turnoInicio: string | null;
  vehiculo: string;
}

export interface CameraStatus {
  id: string;
  habitaciones: number[];
  estado: 'funciona' | 'sin_imagen' | 'sin_conexion';
  /** Última señal buena, si no está funcionando. */
  desde: Date | null;
  /** Habitaciones cuyo registro depende de esta cámara. */
  llevaRegistroDe: number[];
}

export type DetectadaConFotos = Detectada & { vehiculo: string | null; fotos: CuandoFoto[]; minutosSinImagen: number };

export interface GatePass {
  id: string;
  camara: string;
  momento: Date;
  vehiculo: 'auto' | 'moto';
}

export interface DayControl {
  fecha: string;
  camaras: CameraStatus[];
  /** Lo que vieron las cámaras, por hora de entrada. */
  estadias: DetectadaConFotos[];
  comparaciones: Comparacion<DetectadaConFotos>[];
  /** Vehículos que entraron y salieron, contra las habitaciones que se ocuparon. Null si no se cuentan. */
  entradas: ControlEntradas | null;
  /** Personas vistas en una cochera vacía, sin estadía que lo explique. */
  avisos: { habitacion: number; inicio: Date; fin: Date }[];
}

export interface ICameraRepository {
  /** Indica si la cámara lleva el registro de esta habitación. */
  usaCamara(habitacionId: number): Promise<boolean>;
  sincronizar(datos: CameraSyncData): Promise<CameraRoomChange[]>;
  guardarPasos(pasos: GatePass[]): Promise<void>;
  /** Devuelve false si la estadía todavía no llegó. */
  guardarFoto(estadiaId: string, cual: CuandoFoto, jpg: Buffer): Promise<boolean>;
  leerFoto(estadiaId: string, cual: CuandoFoto): Promise<Buffer | null>;
  borrarFotosVencidas(): Promise<void>;
  /** Día operativo: de 07:00 a 07:00, igual que la planilla. */
  controlDelDia(fecha: string): Promise<DayControl>;
}
