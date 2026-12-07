import crypto from 'crypto';

const endpoints = {
  cn: 'https://openapi.tuyacn.com',
  us: 'https://openapi.tuyaus.com',
  'us-e': 'https://openapi-ueaz.tuyaus.com',
  eu: 'https://openapi.tuyaeu.com',
};

export class TuyaDeviceClient {
  private token = '';
  private tokenExpiresAt = 0;

  constructor(
    private accessId: string,
    private accessSecret: string,
    private region: keyof typeof endpoints,
  ) {}

  private async request<T>(method: string, path: string, body = '', token = ''): Promise<T> {
    const timestamp = Date.now().toString();
    const digest = crypto.createHash('sha256').update(body).digest('hex');
    const stringToSign = `${method}\n${digest}\n\n${path}`;
    const sign = crypto.createHmac('sha256', this.accessSecret)
      .update(this.accessId + token + timestamp + stringToSign).digest('hex').toUpperCase();
    const response = await fetch(endpoints[this.region] + path, {
      method,
      headers: {
        client_id: this.accessId,
        access_token: token,
        t: timestamp,
        sign,
        sign_method: 'HMAC-SHA256',
        'Content-Type': 'application/json',
      },
      body: body || undefined,
      signal: AbortSignal.timeout(10_000),
    });
    const data = await response.json() as { success: boolean; result: T; code?: number; msg?: string };
    if (!response.ok || !data.success) {
      this.tokenExpiresAt = 0;
      throw new Error(`Tuya ${data.code ?? response.status}: ${data.msg ?? 'Request failed'}`);
    }
    return data.result;
  }

  private async accessToken(): Promise<string> {
    if (Date.now() >= this.tokenExpiresAt) {
      const result = await this.request<{ access_token: string; expire_time: number }>('GET', '/v1.0/token?grant_type=1');
      this.token = result.access_token;
      this.tokenExpiresAt = Date.now() + Math.max(0, result.expire_time - 60) * 1000;
    }
    return this.token;
  }

  async inspectDevice(deviceId: string) {
    const token = await this.accessToken();
    const path = `/v1.0/devices/${encodeURIComponent(deviceId)}`;
    const device = await this.request<{ online: boolean; status: { code: string; value: unknown }[] }>('GET', path, '', token);
    const functions = await this.request<{ functions: { code: string; type: string; values: string }[] }>('GET', `${path}/functions`, '', token);
    return { online: device.online, status: device.status, functions: functions.functions };
  }

  async switchOff(deviceId: string): Promise<void> {
    const token = await this.accessToken();
    const path = `/v1.0/devices/${encodeURIComponent(deviceId)}`;
    const result = await this.request<{ functions: { code: string }[] }>('GET', `${path}/functions`, '', token);
    const command = result.functions.find(({ code }) => code === 'switch_1' || code === 'switch');
    if (!command) throw new Error('El dispositivo no expone un comando de switch compatible');
    const accepted = await this.request<boolean>('POST', `${path}/commands`, JSON.stringify({
      commands: [{ code: command.code, value: false }],
    }), token);
    if (!accepted) throw new Error('Tuya no aceptó el apagado');
  }
}
