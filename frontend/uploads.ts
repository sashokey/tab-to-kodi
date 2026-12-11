class UploadQueue {
  private sending = Promise.resolve()
  private pendingBytes = 0
  private readonly cancellation = new AbortController()
  private errors = 0

  constructor(
    private readonly path: string,
    private readonly limits: Pick<ServerSettings, "maxChunkBytes" | "maxQueueBytes">,
    private readonly fail: (message: string) => void,
  ) {}

  get bytes() { return this.pendingBytes }
  get failures() { return this.errors }

  close() {
    this.cancellation.abort()
  }

  enqueue(data: Blob) {
    if (this.cancellation.signal.aborted || !data.size) return
    if (this.pendingBytes + data.size > this.limits.maxQueueBytes) {
      this.fail("The capture queue filled up. Start again to resume.")
      return
    }
    this.pendingBytes += data.size
    this.sending = this.sending.then(() => this.send(data)).catch(error => {
      if (this.cancellation.signal.aborted) return
      this.errors++
      this.fail(errorMessage(error))
    }).finally(() => {
      this.pendingBytes -= data.size
    })
  }

  private async send(data: Blob) {
    const limit = this.limits.maxChunkBytes
    for (let offset = 0; offset < data.size && !this.cancellation.signal.aborted; offset += limit) {
      const part = data.size <= limit ? data : data.slice(offset, offset + limit)
      await Server.request(this.path, "POST", part, { signal: this.cancellation.signal })
    }
  }
}
