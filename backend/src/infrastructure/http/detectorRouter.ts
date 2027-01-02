import { createHash, timingSafeEqual } from 'crypto';
import express from 'express';
import { z } from 'zod';
import { ICameraRepository } from '../../application/ports/ICameraRepository';
import { SSEBroadcaster } from '../../application/use-cases/HandleTuyaStatusReport';

const fecha = z.string().datetime({ offset: true }).transform((v) => new Date(v));
const habitacion = z.number().int().positive();
const camara = z.string().regex(/^[A-Za-z0-9_-]{1,50}$/);
const version = z.number().int().positive();

const envio = z.object({
  enviado: fecha,
  camaras: z.array(z.object({
    id: camara, habitaciones: z.array(habitacion).max(50), ultimaImagen: fecha.nullable(),
    imagenDesde: fecha.nullish(),
    posicion: z.object({ estado: z.enum(['movida', 'distinta']), desde: fecha }).nullish(),
  })).min(1).max(50),
  estados: z.array(z.object({ habitacion, desde: fecha.nullable() })).max(200),
  estadias: z.array(z.object({
    id: z.string().uuid(), version, camara, habitacion, inicio: fecha, inicioIncierto: z.boolean(),
    fin: fecha.nullable(), finIncierto: z.boolean(), segundosSinImagen: z.number().min(0).max(1e9),
    vehiculo: z.enum(['auto', 'moto']).nullable(),
  }).refine((e) => !e.fin || e.fin >= e.inicio)).max(100),
  avisos: z.array(z.object({
    id: z.string().uuid(), version, camara, habitacion, inicio: fecha, fin: fecha, estadiaId: z.string().uuid().nullable(),
  })).max(100),
});

const entradas = z.object({
  pasos: z.array(z.object({ id: z.string().uuid(), camara, momento: fecha, vehiculo: z.enum(['auto', 'moto']) })).max(100),
});

const resumen = (texto: string) => createHash('sha256').update(texto).digest();

/** Única puerta de entrada del detector. Su clave no sirve para ninguna otra cosa. */
export function createDetectorRouter(camaras: ICameraRepository, sse: SSEBroadcaster, clave: string) {
  const esperado = resumen(`Bearer ${clave}`);
  const router = express.Router();

  router.use((req, res, next) => {
    if (!timingSafeEqual(resumen(req.headers.authorization ?? ''), esperado)) {
      return res.status(401).json({ error: 'Clave del detector inválida' });
    }
    next();
  });

  router.put('/fotos/:id/:cual', express.raw({ type: 'image/jpeg', limit: '300kb' }), async (req, res) => {
    const id = z.string().uuid().safeParse(req.params.id);
    const cual = z.enum(['inicio', 'fin', 'aviso']).safeParse(req.params.cual);
    const jpg = req.body;
    if (!id.success || !cual.success || !Buffer.isBuffer(jpg) || jpg[0] !== 0xff || jpg[1] !== 0xd8) {
      return res.status(400).json({ error: 'Foto inválida' });
    }
    try {
      const guardada = await camaras.guardarFoto(id.data, cual.data, jpg);
      res.status(guardada ? 200 : 409).json({ success: guardada });
    } catch (error) {
      console.error('[Cámaras] Error guardando una foto:', error);
      res.status(500).json({ error: 'No se pudo guardar' });
    }
  });

  router.post('/pasos', async (req, res) => {
    const datos = entradas.safeParse(req.body);
    if (!datos.success) return res.status(400).json({ error: 'Datos inválidos' });
    try {
      await camaras.guardarPasos(datos.data.pasos);
      res.json({ success: true });
    } catch (error) {
      console.error('[Cámaras] Error guardando los vehículos de la entrada:', error);
      res.status(500).json({ error: 'No se pudo guardar' });
    }
  });

  router.post('/sync', async (req, res) => {
    const datos = envio.safeParse(req.body);
    if (!datos.success) {
      return res.status(400).json({ error: 'Datos inválidos', campos: datos.error.issues.map((i) => i.path.join('.')) });
    }
    try {
      for (const cambio of await camaras.sincronizar(datos.data)) {
        sse.broadcast({
          type: 'ROOM_STATUS_CHANGED',
          timestamp: new Date().toISOString(),
          data: { ...cambio, limpiezaInicio: null },
        });
      }
      res.json({ success: true });
    } catch (error) {
      console.error('[Cámaras] Error guardando el envío del detector:', error);
      res.status(500).json({ error: 'No se pudo guardar' });
    }
  });

  return router;
}
