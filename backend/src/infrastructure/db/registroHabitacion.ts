import { pool } from './PostgresPool';
import { PostgresCameraRepository } from './PostgresCameraRepository';

// Uso: npm run registro -- <habitación> <camara|switch>
async function main() {
  const [habitacion, registro] = process.argv.slice(2);
  try {
    if (!/^\d+$/.test(habitacion ?? '') || (registro !== 'camara' && registro !== 'switch')) {
      throw new Error('Uso: npm run registro -- <habitación> <camara|switch>');
    }
    await new PostgresCameraRepository(pool).cambiarRegistro(Number(habitacion), registro);
    console.log(`✅ Habitación ${habitacion}: el registro lo lleva ${registro === 'camara' ? 'la cámara' : 'el switch'}.`);
  } catch (err: any) {
    console.error(`❌ ${err.message}`);
    process.exitCode = 1;
  } finally {
    await pool.end();
  }
}

main();
