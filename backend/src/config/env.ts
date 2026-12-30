import dotenv from 'dotenv';
import { z } from 'zod';

dotenv.config();

/** Una clave de cámaras mal cargada apaga esa función, pero nunca impide que arranque el resto del sistema. */
const claveOpcional = (nombre: string, minimo: number) => z.string().optional().transform((clave) => {
  if (!clave || clave.length >= minimo) return clave || undefined;
  console.error(`[Cámaras] ${nombre} debe tener al menos ${minimo} caracteres: esa función queda desactivada.`);
  return undefined;
});

const envSchema = z.object({
  NODE_ENV: z.enum(['development', 'production', 'test']).default('development'),
  PORT: z.string().default('10000').transform((v) => parseInt(v, 10)),
  DATABASE_URL: z.string().min(1, 'DATABASE_URL es obligatoria'),
  TUYA_ACCESS_ID: z.string().min(1, 'TUYA_ACCESS_ID es obligatorio'),
  TUYA_ACCESS_SECRET: z.string().min(1, 'TUYA_ACCESS_SECRET es obligatorio'),
  TUYA_ENV: z.enum(['prod', 'test']).default('prod'),
  TUYA_REGION: z.enum(['cn', 'us', 'us-e', 'eu']).default('us'),
  // Opcional: sin esta clave, el sistema no recibe datos del detector de cámaras.
  DETECTOR_TOKEN: claveOpcional('DETECTOR_TOKEN', 32),
  // Opcional: sin esta clave, la sección "Registro de cámaras" queda desactivada.
  ESTELA_CLAVE: claveOpcional('ESTELA_CLAVE', 10),
  TELEGRAM_BOT_TOKEN: z.string().min(1, 'TELEGRAM_BOT_TOKEN es obligatorio'),
  TELEGRAM_ADMIN_CHAT_ID: z.string().min(1, 'TELEGRAM_ADMIN_CHAT_ID es obligatorio'),
});

export const env = envSchema.parse(process.env);
