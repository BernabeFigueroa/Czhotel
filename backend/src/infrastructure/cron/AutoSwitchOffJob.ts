import { IRoomRepository } from '../../application/ports/IRoomRepository';

const MAX_OCCUPANCY_MS = 120 * 60_000;

export class AutoSwitchOffJob {
  private timer?: ReturnType<typeof setInterval>;
  private running = false;
  private stopped = true;

  constructor(
    private roomRepo: IRoomRepository,
    private devices: { switchOff(deviceId: string): Promise<void> },
    private camaras?: { usaCamara(habitacionId: number): Promise<boolean> },
  ) {}

  start() {
    this.stopped = false;
    void this.check();
    this.timer = setInterval(() => void this.check(), 15_000);
  }

  stop() {
    this.stopped = true;
    clearInterval(this.timer);
  }

  async check() {
    if (this.running || this.stopped) return;
    this.running = true;
    try {
      const rooms = await this.roomRepo.findAllWithTodayCounts();
      for (const room of rooms) {
        if (this.stopped) break;
        if (room.estadoActual !== 'OCUPADA' || !room.turnoActualInicio || !room.tuyaDeviceId) continue;
        const elapsed = Date.now() - new Date(room.turnoActualInicio).getTime();
        if (!Number.isFinite(elapsed) || elapsed < MAX_OCCUPANCY_MS) continue;
        if (await this.camaras?.usaCamara(room.id)) continue;

        // Re-read before sending, so an already replaced occupancy is skipped.
        const current = await this.roomRepo.findById(room.id);
        if (current?.estadoActual !== 'OCUPADA' || !current.turnoActualInicio) continue;
        if (new Date(current.turnoActualInicio).getTime() !== new Date(room.turnoActualInicio).getTime()) continue;
        try {
          await this.devices.switchOff(current.tuyaDeviceId);
          console.log(`[AutoSwitchOff] Apagado solicitado para habitación ${room.id}; esperando reporte OFF`);
        } catch (error) {
          console.error(`[AutoSwitchOff] Error en habitación ${room.id}; se reintentará:`, error);
        }
      }
    } catch (error) {
      console.error('[AutoSwitchOff] Error consultando habitaciones:', error);
    } finally {
      this.running = false;
    }
  }
}
