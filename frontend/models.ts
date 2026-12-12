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
type CaptureStats = Readonly<{
  video?: MediaTrackSettings
  audio?: MediaTrackSettings & { suppressLocalAudioPlayback?: boolean }
  requestedMute: boolean
  format: string
  videoBitsPerSecond: number
  audioBitsPerSecond: number
  queuedBytes: number
}>
type CaptureSession = {
  path: string
  captured: MediaStream
  recorder: MediaRecorder
  uploads: UploadQueue
  options: StreamOptions
  mimeType: string
  windowFrameSizes?: WindowFrameSizes
  lastFrame?: FrameSize
  playback: KodiPlayback
  polling?: boolean
  timer?: number
}
type Video = {
  width?: number
  height?: number
  codec_name?: string
  profile?: string
  pix_fmt?: string
  codec?: string
}
type Audio = { codec_name?: string; codec?: string; channels?: number; sample_rate?: number | string; channel_layout?: string }
type SegmentSample = {
  segment?: string
  sampleSeconds?: number
  video?: Video | null
  audio?: Audio | null
  videoMbps?: number
  audioMbps?: number
  overheadMbps?: number
  measuredFps?: number
  videoFrames?: number
  keyFrames?: number
  audioPackets?: number
  maxVideoGapMs?: number | null
  longVideoGaps?: number | null
  corruptPackets?: number
  demuxWarnings?: number
}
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
  peakSegmentMbps?: number | null
  bufferSeconds?: number
  segmentCount?: number
  latest?: SegmentSample | null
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
