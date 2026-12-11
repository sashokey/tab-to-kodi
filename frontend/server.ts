namespace Server {
  function isRecord(value: unknown): value is Record<string, unknown> {
    return typeof value === "object" && value !== null && !Array.isArray(value)
  }

  export class RequestError extends Error {
    constructor(readonly status: number, message: string) {
      super(message)
    }
  }

  export async function request(path: string, method = "GET", body?: BodyInit, keepalive = false): Promise<Response> {
    const response = await fetch(path, { method, body, keepalive, signal: AbortSignal.timeout(12000) })
    if (!response.ok) {
      const data: unknown = await response.json()
      throw new RequestError(response.status, isRecord(data) && typeof data.error === "string" ? data.error : "Request failed.")
    }
    return response
  }

  export async function readJson<T>(path: string, method = "GET", body?: BodyInit): Promise<T> {
    const response = await request(path, method, body)
    const data: unknown = await response.json()
    return data as T
  }
}
