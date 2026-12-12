type CaptureAudio = MediaTrackConstraints & { suppressLocalAudioPlayback: boolean }
type RecorderOptions = MediaRecorderOptions & {
  videoBitsPerSecond: number
  videoKeyFrameIntervalDuration: number
}
type HlsSettings = { segmentSeconds: number; playlistSize: number; startBufferSeconds: number }
type FrameSize = { width: number; height: number }
type WindowFrameSizes = { expected: FrameSize; alternate?: FrameSize }

type KodiDestination = { kodiHost: string; kodiPort: number }
type KodiDisplayMode = FrameSize & { fps: number }
type TimedDisplay = { size: KodiDisplayMode; checkedAt: number }
type WindowCapture = { source: "manual"; size: FrameSize } | ({ source: "kodi" } & TimedDisplay)

type NumberRule = { min: number; max: number; step: number | "any" }
type ServerSettings = {
  numberRules: Record<string, NumberRule>
  kodiRanges: [number, number][]
  maxChunkBytes: number
  maxQueueBytes: number
  videoBitsPerSecond: number
  kodiHost: string
  kodiPort: number
  httpPort: number
  hls: HlsSettings
  preferences?: Record<string, unknown>
}
type StreamOptions = {
  capture: { video: MediaTrackConstraints; audio: CaptureAudio | false; selfBrowserSurface: "exclude"; monitorTypeSurfaces: "exclude" }
  recorder: RecorderOptions
  chunkMs: number
  server: HlsSettings & KodiDestination & { videoBitsPerSecond: number; audioBitsPerSecond: number; keyframeMs: number; fps: number }
}
type CapturePlan = {
  hls: { requestedSeconds: number; targetSeconds: number; nominalBytes: number; maximumBytes: number }
  fragmentBytes: number
  freeBytes: number
  lateFrameBytes: number
  queueWarning: boolean
  frameRisk: boolean
  suggestedKeyframeMs: number | null
}
type CaptureStats = Readonly<{
  video?: MediaTrackSettings
  audio?: MediaTrackSettings & { suppressLocalAudioPlayback?: boolean }
  requestedMute: boolean
  queuedBytes: number
}>
type CaptureSession = {
  path: string
  captured: MediaStream
  recorder: MediaRecorder
  uploads: UploadQueue
  options: StreamOptions
  windowFrameSizes?: WindowFrameSizes
  lastFrame?: FrameSize
  playback: KodiPlayback
  polling?: boolean
  timer?: number
}
type Video = {
  width?: number
  height?: number
  codec?: string
}
type Audio = { codec?: string; channels?: number }
type PublishedSegment = { segment: string; sampleSeconds: number; ageSeconds: number }
type Transfer = {
  ingestedBytes?: number
  ingestedChunks?: number
  uploadErrors?: number
  segmentsServed?: number
  bytesServed?: number
  missingSegments?: number
  interruptedSegments?: number
}
type StreamStatus = {
  ready: boolean
  error?: string | null
  averageMbps?: number | null
  targetSeconds?: number
  bufferSeconds?: number
  segmentCount?: number
  latest?: PublishedSegment | null
  transfer?: Transfer
}
type Playback = {
  time?: { hours?: number; minutes?: number; seconds?: number } | null
  cachePercent?: number | null
  speed?: number | null
  video?: Video | null
  fps?: string | null
  videoDecoder?: string | null
  audio?: Audio | null
  audioDecoder?: string | null
  audioSampleRate?: string | null
  audioLayout?: string | null
}
