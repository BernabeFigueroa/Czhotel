import { describe, expect, it } from 'vitest';
import { controlarEntradas, EstadiaVista, PasoEntrada } from '../../backend/src/domain/controlarEntradas';

const T0 = new Date('2026-12-30T22:00:00Z').getTime();
const en = (min: number) => new Date(T0 + min * 60_000);
const paso = (min: number, vehiculo = 'auto'): PasoEntrada => ({ id: `p${min}`, momento: en(min), vehiculo });
const estadia = (habitacion: number, min: number, inicioIncierto = false): EstadiaVista =>
  ({ id: `e${habitacion}`, habitacion, inicio: en(min), inicioIncierto });
const controlar = (p: PasoEntrada[], e: EstadiaVista[], { ahora = 1000, cocheras = true, entrada = true } = {}) => {
  const c = controlarEntradas(p, e, () => cocheras, () => entrada, en(ahora));
  return [c.pasos.map((x) => x.resultado), c.sinVehiculo.map((x) => x.habitacion)];
};

describe('Control de la entrada contra las habitaciones', () => {
  it('cada vehículo que entra y ocupa queda controlado', () => {
    expect(controlar([paso(0), paso(1, 'moto')], [estadia(5, 3), estadia(6, 4)])).toEqual([['ocupo', 'ocupo'], []]);
  });

  it('acepta hasta 15 minutos de demora y 2 de adelanto', () => {
    expect(controlar([paso(0)], [estadia(5, 15)])).toEqual([['ocupo'], []]);
    expect(controlar([paso(0)], [estadia(5, -2)])).toEqual([['ocupo'], []]);
    expect(controlar([paso(0)], [estadia(5, 16)])).toEqual([['a_revisar'], [5]]);
  });

  it('dos vehículos para una sola habitación dejan uno a revisar', () => {
    expect(controlar([paso(0), paso(1)], [estadia(5, 3)])).toEqual([['ocupo', 'a_revisar'], []]);
  });

  it('empareja la mayor cantidad posible', () => {
    // Si la primera habitación tomara el vehículo más cercano, la segunda quedaría sin ninguno.
    expect(controlar([paso(0), paso(10)], [estadia(5, 11), estadia(6, 24)])).toEqual([['ocupo', 'ocupo'], []]);
  });

  it('no marca al que entró recién ni lo que no se pudo ver', () => {
    expect(controlar([paso(0)], [], { ahora: 22 })).toEqual([['en_curso'], []]);
    expect(controlar([paso(0)], [], { ahora: 23 })).toEqual([['a_revisar'], []]);
    expect(controlar([paso(0)], [], { cocheras: false })).toEqual([['sin_imagen'], []]);
    expect(controlar([], [estadia(5, 3)], { entrada: false })).toEqual([[], []]);
    expect(controlar([], [estadia(5, 3, true)])).toEqual([[], []]);
  });
});
