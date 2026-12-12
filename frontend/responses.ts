namespace Responses {
  const record = Server.isRecord
  const finite = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value)
  const positive = (value: unknown): value is number => finite(value) && value > 0
  const integer = (value: unknown): value is number => positive(value) && Number.isSafeInteger(value)
  const port = (value: unknown) => integer(value) && value <= 65535
  const text = (value: unknown) => typeof value === "string"
  const nullableNumber = (value: unknown) => value == null || finite(value)
  const nullableText = (value: unknown) => value == null || text(value)

  function optional(data: Record<string, unknown>, accepts: (value: unknown) => boolean, ...keys: string[]) {
    return keys.every(key => data[key] === undefined || accepts(data[key]))
  }

  function numberRules(data: unknown) {
    return record(data) && NUMERIC_FIELDS.every(key => Object.hasOwn(data, key)) &&
      Object.values(data).every(rule => record(rule) && finite(rule.min) && finite(rule.max) &&
        rule.min <= rule.max && (rule.step === "any" || positive(rule.step)))
  }

  function ranges(data: unknown) {
    return Array.isArray(data) && data.length > 0 && data.every(pair =>
      Array.isArray(pair) && pair.length === 2 && pair.every(Number.isSafeInteger) &&
      pair[0] >= 0 && pair[0] <= pair[1] && pair[1] <= 0xffffffff)
  }

  export function settings(data: unknown): data is ServerSettings {
    return record(data) && numberRules(data.numberRules) && ranges(data.kodiRanges) &&
      integer(data.maxChunkBytes) && integer(data.maxQueueBytes) && integer(data.videoBitsPerSecond) &&
      text(data.kodiHost) && port(data.kodiPort) && port(data.httpPort) &&
      record(data.hls) && positive(data.hls.segmentSeconds) && integer(data.hls.playlistSize) &&
      positive(data.hls.startBufferSeconds) && optional(data, record, "preferences")
  }

  export function session(data: unknown): data is { id: string } {
    return record(data) && typeof data.id === "string" && /^[0-9a-f]{32}$/.test(data.id)
  }

  export function display(data: unknown): data is KodiDisplayMode {
    return record(data) && integer(data.width) && integer(data.height) && positive(data.fps)
  }

  export function scale(data: unknown): data is { scale: number } {
    return record(data) && positive(data.scale)
  }

  export function plan(data: unknown): data is CapturePlan {
    if (!record(data) || !record(data.hls)) return false
    const hls = data.hls
    return positive(hls.requestedSeconds) && integer(hls.targetSeconds) &&
      integer(hls.nominalBytes) && integer(hls.maximumBytes) && hls.nominalBytes <= hls.maximumBytes &&
      integer(data.fragmentBytes) && integer(data.lateFrameBytes) && data.fragmentBytes <= data.lateFrameBytes &&
      (data.freeBytes === 0 || integer(data.freeBytes)) &&
      typeof data.queueWarning === "boolean" && typeof data.frameRisk === "boolean" &&
      (data.suggestedKeyframeMs === null || integer(data.suggestedKeyframeMs))
  }

  function publishedSegment(data: unknown) {
    return data == null || (record(data) && typeof data.segment === "string" &&
      /^segment-[0-9]{6,19}\.ts$/.test(data.segment) && positive(data.sampleSeconds) &&
      finite(data.ageSeconds) && data.ageSeconds >= 0)
  }

  function transfer(data: unknown) {
    return record(data) && optional(data, finite, "ingestedChunks", "ingestedBytes", "uploadErrors",
      "segmentsServed", "bytesServed", "missingSegments", "interruptedSegments")
  }

  export function status(data: unknown): data is StreamStatus {
    return record(data) && typeof data.ready === "boolean" && nullableText(data.error) &&
      optional(data, finite, "bufferSeconds", "segmentCount") &&
      optional(data, nullableNumber, "averageMbps") && optional(data, integer, "targetSeconds") &&
      publishedSegment(data.latest) && optional(data, transfer, "transfer")
  }

  export function playback(data: unknown): data is { playback: Playback | null } {
    if (!record(data)) return false
    const player = data.playback
    if (player === null) return true
    return record(player) && nullableNumber(player.speed) && nullableNumber(player.cachePercent) &&
      (player.video == null || (record(player.video) && optional(player.video, finite, "width", "height") &&
        optional(player.video, text, "codec"))) &&
      (player.audio == null || (record(player.audio) && optional(player.audio, finite, "channels") &&
        optional(player.audio, text, "codec"))) &&
      (player.time == null || (record(player.time) && optional(player.time, finite, "hours", "minutes", "seconds"))) &&
      optional(player, nullableText, "fps", "videoDecoder", "audioDecoder", "audioSampleRate", "audioLayout")
  }
}
