import { env } from './config/env';
import { pool } from './infrastructure/db/PostgresPool';
import { 
  PostgresRoomRepository, 
  PostgresShiftRepository, 
  PostgresProductRepository 
} from './infrastructure/db/PostgresRepositories';
import { TelegramBotService } from './infrastructure/telegram/TelegramBotService';
import { SSEManager } from './infrastructure/http/sse/SSEManager';
import { HandleTuyaStatusReportUseCase } from './application/use-cases/HandleTuyaStatusReport';
import { GenerateDailySummaryUseCase } from './application/use-cases/GenerateDailySummary';
import { TuyaPulsarConsumer } from './infrastructure/iot/TuyaPulsarClient';
import { DailySummaryJob } from './infrastructure/cron/DailySummaryJob';
import { AutoSwitchOffJob } from './infrastructure/cron/AutoSwitchOffJob';
import { TuyaDeviceClient } from './infrastructure/iot/TuyaDeviceClient';
import { createHttpServer } from './infrastructure/http/server';
import { createDetectorRouter } from './infrastructure/http/detectorRouter';
import { createEstelaRouter } from './infrastructure/http/estelaRouter';
import { PostgresCameraRepository } from './infrastructure/db/PostgresCameraRepository';

async function bootstrap() {
  console.log('🚀 Iniciando Sistema de Control de Turnos IoT (18 Habitaciones)...');

  // 1. Repositorios y Servicios de Infraestructura
  const roomRepo = new PostgresRoomRepository(pool);
  const shiftRepo = new PostgresShiftRepository(pool);
  const productRepo = new PostgresProductRepository(pool);
  const cameraRepo = new PostgresCameraRepository(pool);
  const telegramService = new TelegramBotService(env.TELEGRAM_BOT_TOKEN, env.TELEGRAM_ADMIN_CHAT_ID);
  const sseManager = new SSEManager();

  // 2. Casos de Uso
  const handleStatusReportUseCase = new HandleTuyaStatusReportUseCase(
    roomRepo,
    shiftRepo,
    productRepo,
    telegramService,
    sseManager,
    cameraRepo
  );

  const dailySummaryUseCase = new GenerateDailySummaryUseCase(
    shiftRepo,
    roomRepo,
    telegramService
  );

  // 3. Cron Job (Resumen 06:00 AM)
  const cronJob = new DailySummaryJob(dailySummaryUseCase);
  cronJob.start();

  // 4. Consumidor Tuya Pulsar
  const tuyaConsumer = new TuyaPulsarConsumer(
    env.TUYA_ACCESS_ID,
    env.TUYA_ACCESS_SECRET,
    env.TUYA_ENV,
    env.TUYA_REGION,
    handleStatusReportUseCase
  );
  tuyaConsumer.start();

  const autoSwitchOffJob = new AutoSwitchOffJob(roomRepo, new TuyaDeviceClient(
    env.TUYA_ACCESS_ID, env.TUYA_ACCESS_SECRET, env.TUYA_REGION,
  ), cameraRepo);
  autoSwitchOffJob.start();

  // 5. Servidor HTTP (Express)
  const detectorRouter = env.DETECTOR_TOKEN
    ? createDetectorRouter(cameraRepo, sseManager, env.DETECTOR_TOKEN)
    : undefined;
  const estelaRouter = env.ESTELA_CLAVE
    ? createEstelaRouter(cameraRepo, env.ESTELA_CLAVE, env.NODE_ENV === 'production')
    : undefined;
  const borrarFotos = () => cameraRepo.borrarFotosVencidas()
    .catch((error) => console.error('[Cámaras] No se pudieron borrar las fotos vencidas:', error));
  void borrarFotos();
  setInterval(borrarFotos, 60 * 60 * 1000);
  const app = createHttpServer(roomRepo, shiftRepo, productRepo, sseManager, dailySummaryUseCase, detectorRouter, estelaRouter);
  app.listen(env.PORT, () => {
    console.log(`🌐 Servidor HTTP corriendo en http://localhost:${env.PORT}`);
    console.log(`🩺 Health check disponible en http://localhost:${env.PORT}/health`);

    // Keep-alive loop para evitar suspensión por inactividad (cada 9 min)
    const keepAliveUrl = process.env.RENDER_EXTERNAL_URL
      ? `${process.env.RENDER_EXTERNAL_URL}/health`
      : 'https://czhotel.onrender.com/health';

    setInterval(async () => {
      try {
        await fetch(keepAliveUrl);
        console.log(`[KeepAlive] Ping ejecutado a ${keepAliveUrl}`);
      } catch (err: any) {
        console.warn('[KeepAlive] Error en ping:', err.message);
      }
    }, 9 * 60 * 1000);
  });

  // Manejo de apagado elegante
  const shutdown = async () => {
    console.log('\n🛑 Cerrando servicios con elegancia...');
    tuyaConsumer.stop();
    autoSwitchOffJob.stop();
    await pool.end();
    process.exit(0);
  };

  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
}

bootstrap().catch((err) => {
  console.error('💥 Error crítico en bootstrap:', err);
  process.exit(1);
});
