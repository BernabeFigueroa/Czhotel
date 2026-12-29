import { describe, expect, it } from 'vitest';
import { compararRegistros, Detectada, Registrada } from '../../backend/src/domain/compararRegistros';

const T0 = new Date('2026-12-20T10:00:00Z').getTime();
const en = (min: number) => new Date(T0 + min * 60_000);
let n = 0;
const vio = (inicio: number, fin: number | null, extra: Partial<Detectada> = {}): Detectada => ({
  id: String(++n), habitacion: 5, inicio: en(inicio), fin: fin === null ? null : en(fin),
  inicioIncierto: false, finIncierto: false, precioBase: 40000, registraCamara: false, ...extra,
});
const registro = (inicio: number, fin: number | null, extra: Partial<Registrada> = {}): Registrada => ({
  habitacion: 5, inicio: en(inicio), fin: fin === null ? null : en(fin), tipo: 'TURNO', ...extra,
});
const comparar = (d: Detectada[], r: Registrada[], ahora = 1000, imagen = true) =>
  compararRegistros(d, r, () => imagen, en(ahora)).map((c) => [c.resultado, c.montoARevisar]);

describe('Comparación entre cámara y switch', () => {
  it('tolera hasta 15 minutos', () => {
    expect(comparar([vio(0, 100)], [registro(15, 85)])).toEqual([['coincide', 0]]);
    expect(comparar([vio(0, 100)], [registro(16, 100)])).toEqual([['horario_distinto', 0]]);
  });

  it('detectada sin registrar suma los turnos que corresponden', () => {
    expect(comparar([vio(0, 10)], [])).toEqual([['detectada_sin_registrar', 40000]]);
    expect(comparar([vio(0, 200)], [])).toEqual([['detectada_sin_registrar', 80000]]);
  });

  it('registrada sin detectar, salvo que la cámara no tuviera imagen', () => {
    expect(comparar([], [registro(0, 90)])).toEqual([['registrada_sin_detectar', 0]]);
    expect(comparar([], [registro(0, 90)], 1000, false)).toEqual([['sin_imagen', 0]]);
    expect(comparar([], [registro(0, 10, { tipo: 'LIMPIEZA' })])).toEqual([]);
  });

  it('una estadía que figura como limpieza queda a revisar', () => {
    expect(comparar([vio(0, 14)], [registro(0, 14, { tipo: 'LIMPIEZA' })])).toEqual([['detectada_sin_registrar', 40000]]);
  });

  it('dos clientes en un solo turno registrado', () => {
    expect(comparar([vio(0, 60), vio(70, 130)], [registro(0, 130)])).toEqual([['horario_distinto', 40000]]);
  });

  it('una estadía larga partida por el apagado a las 2 horas no suma diferencia', () => {
    expect(comparar([vio(0, 200)], [registro(0, 120), registro(121, 200)])).toEqual([['horario_distinto', 0]]);
  });

  it('dos usos seguidos no se mezclan aunque se toquen', () => {
    expect(comparar([vio(0, 90), vio(95, 200)], [registro(0, 97), registro(98, 200)]))
      .toEqual([['coincide', 0], ['coincide', 0]]);
  });

  it('con hora aproximada no afirma que el horario es distinto', () => {
    expect(comparar([vio(40, 100, { inicioIncierto: true })], [registro(0, 100)])).toEqual([['revisar', 0]]);
  });

  it('lo que recién empieza todavía no es una diferencia', () => {
    expect(comparar([vio(0, null)], [], 10)).toEqual([['en_curso', 0]]);
    expect(comparar([vio(0, null)], [], 20)).toEqual([['detectada_sin_registrar', 40000]]);
    expect(comparar([], [registro(0, null)], 10)).toEqual([['en_curso', 0]]);
    expect(comparar([vio(0, null)], [registro(2, null)], 60)).toEqual([['coincide', 0]]);
  });

  it('no compara habitaciones distintas ni las que registra la cámara', () => {
    expect(comparar([vio(0, 90, { registraCamara: true })], [])).toEqual([['registro_camara', 0]]);
    expect(comparar([vio(0, 90)], [registro(0, 90, { habitacion: 6 })])).toHaveLength(2);
  });
});
