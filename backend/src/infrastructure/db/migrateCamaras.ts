import fs from 'fs';
import path from 'path';
import { pool } from './PostgresPool';

// Crea las tablas de las cámaras. Se puede ejecutar más de una vez.
async function migrate() {
  try {
    await pool.query(fs.readFileSync(path.join(__dirname, 'camaras.sql'), 'utf8'));
    console.log('✅ Tablas de cámaras listas. Todas las habitaciones siguen con su registro actual.');
  } catch (err: any) {
    console.error('❌ Error creando las tablas de cámaras:', err.message);
    process.exitCode = 1;
  } finally {
    await pool.end();
  }
}

migrate();
