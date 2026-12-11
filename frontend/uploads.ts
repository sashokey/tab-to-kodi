class UploadQueue {
  private sending = Promise.resolve()
  private pendingBytes = 0
  private closed = false
  private errors = 0
  private static readonly capacity = 32 * 1024 * 1024

  constructor(
    private readonly path: string,
    private readonly limit: number,
    private readonly fail: (message: string) => void,
  ) {}

  get bytes() { return this.pendingBytes }
  get failures() { return this.errors }

  close() {
    this.closed = true
  }

  enqueue(data: Blob) {
    if (this.closed || !data.size) return
    if (this.pendingBytes + data.size > UploadQueue.capacity) {
      this.fail("The capture queue filled up. Start again to resume.")
      return
    }
    this.pendingBytes += data.size
    this.sending = this.sending.then(() => this.send(data)).catch(error => {
      if (this.closed) return
      this.errors++
      this.fail(errorMessage(error))
    }).finally(() => {
      this.pendingBytes -= data.size
    })
  }

  private async send(data: Blob) {
    for (let offset = 0; offset < data.size && !this.closed; offset += this.limit) {
      const part = data.size <= this.limit ? data : data.slice(offset, offset + this.limit)
      await Server.request(this.path, "POST", part)
    }
  }
}
