namespace Server {
  export function isRecord(value: unknown): value is Record<string, unknown> {
    return typeof value === "object" && value !== null && !Array.isArray(value)
  }

  export class RequestError extends Error {
    constructor(readonly status: number, message: string) {
      super(message)
    }
  }

  type RequestOptions = Pick<RequestInit, "signal" | "keepalive">

  export async function request(path: string, method = "GET", body?: BodyInit, options: RequestOptions = {}): Promise<Response> {
    const timeout = AbortSignal.timeout(12000)
    const signal = options.signal ? AbortSignal.any([options.signal, timeout]) : timeout
    const response = await fetch(path, { method, body, keepalive: options.keepalive, signal })
    if (!response.ok) {
      const data: unknown = await response.json()
      throw new RequestError(response.status, isRecord(data) && typeof data.error === "string" ? data.error : "Request failed.")
    }
    return response
  }

  export async function readJson<T>(path: string, accepts: (data: unknown) => data is T,
    method = "GET", body?: BodyInit): Promise<T> {
    const response = await request(path, method, body)
    const data: unknown = await response.json()
    if (!accepts(data)) throw new Error("Invalid server response. Restart the local server and reload this page.")
    return data
  }
}
