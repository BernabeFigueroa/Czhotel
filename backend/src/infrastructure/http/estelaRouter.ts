import { createHash, createHmac, timingSafeEqual } from 'crypto';
import express from 'express';
import { z } from 'zod';
import { CuandoFoto, ICameraRepository } from '../../application/ports/ICameraRepository';

const COOKIE = 'chezz_estela';
const DIAS_SESION = 30;
const MAX_FALLOS = 20;
const VENTANA_FALLOS_MS = 15 * 60_000;

const iguales = (a: string, b: string) =>
  timingSafeEqual(createHash('sha256').update(a).digest(), createHash('sha256').update(b).digest());

/** Datos de las cámaras para la dueña. Todo lo que entrega exige haber ingresado la clave. */
export function createEstelaRouter(camaras: ICameraRepository, clave: string, cookieSegura: boolean) {
  const firma = (vence: string) => createHmac('sha256', `sesion:${clave}`).update(vence).digest('hex');
  const opciones = { httpOnly: true, secure: cookieSegura, sameSite: 'strict' as const, path: '/api/estela' };
  let fallos: number[] = [];
  const router = express.Router();
  router.use((_req, res, next) => {
    res.setHeader('Cache-Control', 'private, no-store');
    next();
  });

  router.post('/sesion', (req, res) => {
    const ahora = Date.now();
    fallos = fallos.filter((f) => ahora - f < VENTANA_FALLOS_MS);
    if (fallos.length >= MAX_FALLOS) {
      return res.status(429).json({ error: 'Demasiados intentos. Probá de nuevo en 15 minutos.' });
    }
    if (typeof req.body?.clave !== 'string' || !iguales(req.body.clave, clave)) {
      fallos.push(ahora);
      return res.status(401).json({ error: 'La clave no es correcta.' });
    }
    const vence = String(ahora + DIAS_SESION * 86_400_000);
    res.cookie(COOKIE, `${vence}.${firma(vence)}`, { ...opciones, maxAge: DIAS_SESION * 86_400_000 });
    res.json({ success: true });
  });

  router.delete('/sesion', (_req, res) => {
    res.clearCookie(COOKIE, opciones);
    res.json({ success: true });
  });

  router.use((req, res, next) => {
    const valor = req.headers.cookie?.split(/;\s*/).find((c) => c.startsWith(`${COOKIE}=`))?.slice(COOKIE.length + 1);
    const [vence = '', recibida = ''] = (valor ?? '').split('.');
    if (!iguales(recibida, firma(vence)) || !(Number(vence) > Date.now())) {
      return res.status(401).json({ error: 'Hace falta la clave.' });
    }
    next();
  });

  router.get('/camaras', async (req, res) => {
    const fecha = z.string().date().safeParse(req.query.fecha);
    if (!fecha.success) return res.status(400).json({ error: 'Fecha inválida' });
    try {
      res.json(await camaras.controlDelDia(fecha.data));
    } catch (error) {
      console.error('[Cámaras] Error leyendo el control del día:', error);
      res.status(500).json({ error: 'No se pudieron leer los datos' });
    }
  });

  router.get('/fotos/:id/:cual', async (req, res) => {
    const id = z.string().uuid().safeParse(req.params.id);
    const cual = z.enum(['inicio', 'fin', 'aviso']).safeParse(req.params.cual);
    if (!id.success || !cual.success) return res.status(400).end();
    try {
      const jpg = await camaras.leerFoto(id.data, cual.data as CuandoFoto);
      if (!jpg) return res.status(404).end();
      res.type('image/jpeg').send(jpg);
    } catch (error) {
      console.error('[Cámaras] Error leyendo una foto:', error);
      res.status(500).end();
    }
  });

  return router;
}
