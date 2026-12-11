"use strict"

type Stat = string | number | null | undefined
type CaptureAudio = MediaTrackConstraints & { suppressLocalAudioPlayback: boolean }
type RecorderOptions = MediaRecorderOptions & {
  videoBitsPerSecond: number
  videoKeyFrameIntervalDuration: number
}
type HlsSettings = { segmentSeconds: number; playlistSize: number; startBufferSeconds: number }
type FrameSize = { width: number; height: number }
type WindowFrameSizes = { expected: FrameSize; alternate?: FrameSize }
type DisplayTrackSettings = MediaTrackSettings & { screenPixelRatio?: number }
type KodiDestination = { kodiHost: string; kodiPort: number }
type KodiDisplayMode = FrameSize & { fps: number }
type WindowCapture = { source: "manual"; size: FrameSize } | { source: "kodi"; size: KodiDisplayMode }
type DisplayLookup = { destination: string } & (
  { state: "loading" } | { state: "ready"; mode: KodiDisplayMode; checkedAt: number } | { state: "error"; message: string }
)
type NumberRule = { min: number; max: number; step: number | "any" }
type ServerSettings = {
  numberRules: Record<string, NumberRule>
  kodiRanges: [number, number][]
  maxMediaBytes: number
  maxChunkBytes: number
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
  server: HlsSettings & KodiDestination & { videoBitsPerSecond: number; audioBitsPerSecond: number; keyframeMs: number }
}
type PlaybackMonitor = { polling: boolean; timer?: number }
type CaptureSession = {
  path: string
  captured: MediaStream
  recorder: MediaRecorder
  sending: Promise<void>
  maxChunkBytes: number
  queuedBytes: number
  uploadFailures: number
  options: StreamOptions
  mimeType: string
  windowFrameSizes?: WindowFrameSizes
  lastVideoSize?: string
  ready?: boolean
  connecting?: boolean
  polling?: boolean
  monitor?: PlaybackMonitor
  playAttempted?: boolean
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
  time?: { hours?: number; minutes?: number; seconds?: number }
  cachePercent?: number | null
  speed?: number | null
  video?: Video
  fps?: string | null
  videoDecoder?: string | null
  audio?: Audio
  audioDecoder?: string | null
  audioSampleRate?: string | null
  audioLayout?: string | null
}

const AVC3_MIME_TYPE = "video/mp4;codecs=avc3,mp4a.40.2"
const MIME_TYPES = [AVC3_MIME_TYPE, "video/mp4;codecs=avc1,mp4a.40.2"]
const MAX_QUEUED_BYTES = 32 * 1024 * 1024
const CHROME_SHARING_BAR_DIP = 57
const CHROME_NATIVE_CAPTURE_SIZE_VERSION = 136
const CAPTURE_HEIGHT_STEP_PIXELS = 2
const KODI_DISPLAY_MAX_AGE_MS = 10_000
const WINDOW_FRAME_TIMEOUT_MS = 3000
const CHOOSE_NEW_TAB = "Choose the new tab under Chrome Tab."
const INVALID_SOURCE_URL = "Enter an HTTP or HTTPS URL."
const CAPTURE_SIZE_FIELDS = ["max-width", "max-height"] as const
const FIELD_IDS = [
  ...CAPTURE_SIZE_FIELDS, "fps", "video-mbps", "audio-kbps", "send-audio", "mute-local", "match-kodi-display",
  "kodi-host", "kodi-port", "keyframe-ms", "chunk-ms", "segment-seconds", "playlist-size", "start-buffer",
] as const
const STAT_IDS = [
  "measured-fps", "bitrate", "captured-video", "captured-audio", "local-audio", "recorder-format", "recorder-targets",
  "queued", "ingested", "upload-errors", "window-size", "peak-rate", "segment", "video-format", "audio-format",
  "rates", "frame-count", "audio-packets", "frame-gap", "gap-count", "corrupt", "delivered",
  "delivery-errors", "kodi-state", "kodi-position", "kodi-video", "kodi-audio",
] as const
type FieldId = typeof FIELD_IDS[number]
type PreferenceId = FieldId | "source" | "window-url"
type PreferenceEdits = Partial<Record<PreferenceId, string | number | boolean>>
type StatId = typeof STAT_IDS[number] | "destination" | "target" | "server-info"
type Controls = Record<FieldId, HTMLInputElement> & Record<StatId | "status" | "settings-error", HTMLElement>
  & Record<"source-existing" | "source-new" | "window-url", HTMLInputElement>
  & Record<"start" | "stop" | "play" | "open-window" | "retry-kodi-display", HTMLButtonElement>
  & Record<"capture-settings" | "advanced-settings" | "source-settings", HTMLFieldSetElement>
  & Record<"window-fields" | "kodi-display-fields" | "kodi-display-mode", HTMLElement>

const controlIds = ["start", "stop", "play", "status", "settings-error", "destination", "target", "capture-settings",
  "advanced-settings", "server-info", "source-settings", "source-existing", "source-new",
  "window-fields", "window-url", "open-window", "retry-kodi-display", "kodi-display-fields", "kodi-display-mode",
  ...FIELD_IDS, ...STAT_IDS]
const controls = Object.fromEntries(controlIds.map(id => {
  const element = document.getElementById(id)
  if (!element) throw new Error("Missing control " + id)
  return [id, element]
})) as Controls

let settings: ServerSettings | undefined
let session: CaptureSession | undefined
let openedWindow: WindowCapture | undefined
let displayLookup: DisplayLookup | undefined
let lastOpenedKodiMode: KodiDisplayMode | undefined
let changing = false
const preferenceEditor = crypto.randomUUID()
const latestPreferenceEdit = new Map<string, number>()
const failedPreferenceEdits = new Set<string>()
let preferenceRevision = 0
let unsavedStartBuffer = false

function show(message: string, tone = "normal") {
  controls.status.textContent = message
  if (controls.status.dataset) controls.status.dataset.tone = tone
}

function enableControls() {
  const useNewWindow = controls["source-new"].checked
  const busy = changing || Boolean(session)
  controls.start.disabled = !settings || busy || (useNewWindow && !matchingWindow())
  controls.stop.disabled = !session || changing
  controls.play.disabled = !session?.ready || Boolean(session.connecting) || changing
  controls["capture-settings"].disabled = !settings || busy
  controls["advanced-settings"].disabled = !settings || busy
  controls["source-settings"].disabled = !settings || busy
  controls["window-fields"].hidden = !useNewWindow
  controls["open-window"].disabled = !settings || busy || !requestedWindow()
  controls["mute-local"].disabled = !controls["send-audio"].checked
  controls["audio-kbps"].disabled = !controls["send-audio"].checked
  const segmentMicros = Math.round(number("segment-seconds") * 1_000_000)
  controls["start-buffer"].max = String(number("playlist-size") * segmentMicros / 1_000_000)
  renderDisplayControls()
}

function sourceChanged() {
  openedWindow = undefined
  enableControls()
}

function captureSize(): FrameSize {
  return { width: number("max-width"), height: number("max-height") }
}

function usesKodiDisplay(): boolean {
  return controls["source-new"].checked && controls["match-kodi-display"].checked
}

function kodiDestination(): KodiDestination {
  return { kodiHost: controls["kodi-host"].value.trim(), kodiPort: number("kodi-port") }
}

function destinationKey({ kodiHost, kodiPort }: KodiDestination): string {
  return kodiHost + ":" + kodiPort
}

function validKodiHost(host: string): boolean {
  const octets = host.split(".")
  if (octets.length !== 4 || octets.some(octet => !/^(0|[1-9]\d{0,2})$/.test(octet) || Number(octet) > 255)) return false
  const address = octets.reduce((value, octet) => value * 256 + Number(octet), 0)
  return settings?.kodiRanges.some(([low, high]) => address >= low && address <= high) ?? false
}

function validDestination({ kodiHost, kodiPort }: KodiDestination): boolean {
  const rule = settings?.numberRules["kodi-port"]
  return !!rule && validKodiHost(kodiHost) && Number.isInteger(kodiPort) && kodiPort >= rule.min && kodiPort <= rule.max
}

function currentDisplayLookup(): DisplayLookup | undefined {
  if (displayLookup?.destination === destinationKey(kodiDestination())) return displayLookup
}

async function loadKodiDisplay() {
  const address = kodiDestination()
  if (!settings || !usesKodiDisplay() || !validDestination(address)) {
    displayLookup = undefined
    enableControls()
    return
  }
  if (currentDisplayLookup()) return

  const pending: DisplayLookup = { destination: destinationKey(address), state: "loading" }
  displayLookup = pending
  enableControls()
  let result: DisplayLookup
  try {
    const mode = await readJson<KodiDisplayMode>("/api/kodi-display", "POST", JSON.stringify(address))
    result = { destination: pending.destination, state: "ready", mode, checkedAt: performance.now() }
  } catch (error) {
    result = { destination: pending.destination, state: "error", message: errorMessage(error) }
  }
  if (displayLookup !== pending) return
  displayLookup = result
  enableControls()
}

function displayStatus(lookup: DisplayLookup | undefined): string {
  if (lookup?.state === "ready") {
    const rate = Number(lookup.mode.fps.toFixed(2))
    return "Kodi display: " + resolution(lookup.mode) + " at " + rate + " Hz"
  }
  if (lookup?.state === "error") return lookup.message
  if (!validDestination(kodiDestination())) return "Enter a local Kodi IPv4 address and TCP port."
  return lookup?.state === "loading" ? "Reading Kodi display mode…" : "Waiting for Kodi display mode…"
}

function renderDisplayControls() {
  const automatic = usesKodiDisplay()
  const lookup = currentDisplayLookup()
  controls["kodi-display-fields"].hidden = !controls["source-new"].checked
  controls["kodi-display-mode"].hidden = !automatic
  controls["kodi-display-mode"].textContent = automatic ? displayStatus(lookup) : ""
  controls["retry-kodi-display"].hidden = !automatic || lookup?.state !== "error"
  for (const id of [...CAPTURE_SIZE_FIELDS, "fps"] as const) controls[id].disabled = automatic
}

function requestedWindow(): WindowCapture | undefined {
  if (!usesKodiDisplay()) return { source: "manual", size: captureSize() }
  const lookup = currentDisplayLookup()
  if (lookup?.state === "ready") return { source: "kodi", size: lookup.mode }
}

function matchingWindow(): WindowCapture | undefined {
  const requested = requestedWindow()
  if (!openedWindow || !requested || openedWindow.source !== requested.source) return
  if (requested.source === "kodi") {
    if (openedWindow.size === requested.size) return openedWindow
  } else if (sameFrameSize(openedWindow.size, requested.size)) return openedWindow
}

function validateFields(ids: readonly FieldId[]): boolean {
  const invalid = ids.find(id => controls[id].reportValidity() === false)
  if (!invalid) return true
  show("Check the value for " + invalid.replaceAll("-", " ") + ".", "error")
  controls[invalid].closest("details")?.setAttribute("open", "")
  return false
}

async function openSourceWindow() {
  if (!settings || changing || session || !controls["source-new"].checked) return
  let requested = requestedWindow()
  if (!requested) return
  const lookup = currentDisplayLookup()
  const refresh = requested.source === "kodi" && lookup?.state === "ready" &&
    (lastOpenedKodiMode === requested.size || performance.now() - lookup.checkedAt >= KODI_DISPLAY_MAX_AGE_MS)
  if (refresh) {
    const destination = destinationKey(kodiDestination())
    displayLookup = undefined
    await loadKodiDisplay()
    if (!usesKodiDisplay() || destinationKey(kodiDestination()) !== destination) return
    requested = requestedWindow()
    if (!requested) return
  }
  sourceChanged()
  if (requested.source === "manual" && !validateFields(CAPTURE_SIZE_FIELDS)) return
  changing = true
  enableControls()
  try {
    const address = controls["window-url"].value.trim()
    const url = address ? sourceUrl(address) : undefined
    const { size } = requested
    const { availLeft, availTop } = window.screen as Screen & { availLeft: number; availTop: number }
    const point = JSON.stringify({ x: availLeft + 1, y: availTop + 1 })
    const { scale } = await readJson<{ scale: number }>("/api/display-scale", "POST", point)
    const width = Math.round(size.width / scale)
    const height = Math.round(size.height / scale) + CHROME_SHARING_BAR_DIP
    if (refresh && navigator.userActivation?.isActive === false) {
      show("Kodi display mode is ready. Click Open Window.")
      return
    }
    const popup = window.open("about:blank", "_blank", `popup,width=${width},height=${height}`)
    if (!popup) throw new Error("Chrome blocked the pop-up. Allow pop-ups for Tab to Kodi and try again.")
    popup.opener = null
    if (url) popup.location.replace(url.href)
    else showPopupAddressField(popup)
    openedWindow = requested
    if (requested.source === "kodi") lastOpenedKodiMode = requested.size
    show(url ? "Window opened. Click Start and choose its tab under Chrome Tab." :
      "Window opened. Enter an address there, then click Start and choose its tab under Chrome Tab.")
  } catch (error) {
    show(errorMessage(error), "error")
  } finally {
    changing = false
    enableControls()
  }
}

function showPopupAddressField(popup: Window) {
  const page = popup.document
  page.title = "Tab to Kodi"
  page.documentElement.style.colorScheme = "light dark"
  const form = page.createElement("form")
  form.innerHTML = '<label>URL <input name="url" type="text" inputmode="url" required></label> <button>Open</button>'
  const input = form.elements.namedItem("url") as HTMLInputElement
  input.addEventListener("input", () => input.setCustomValidity(""))
  form.addEventListener("submit", event => {
    event.preventDefault()
    try {
      popup.location.replace(sourceUrl(input.value.trim()).href)
    } catch {
      input.setCustomValidity(INVALID_SOURCE_URL)
      input.reportValidity()
    }
  })
  page.body.append(form)
  input.focus()
}

function sameFrameSize(actual: Partial<FrameSize> | undefined, expected: FrameSize): boolean {
  return actual?.width === expected.width && actual.height === expected.height
}

function allowedWindowFrameSizes(expected: FrameSize, mimeType: string): WindowFrameSizes {
  const alternate = mimeType === AVC3_MIME_TYPE
    ? { width: expected.width, height: expected.height - CAPTURE_HEIGHT_STEP_PIXELS }
    : undefined
  return { expected, alternate }
}

function frameSizeError(actual: Partial<FrameSize> | undefined,
  { expected, alternate }: WindowFrameSizes): string | undefined {
  if (sameFrameSize(actual, expected) || (alternate && sameFrameSize(actual, alternate))) return
  return "Expected " + resolution(expected) + ". Last measured: " +
    (resolution(actual) ?? "unknown") + ". Click Start to measure again."
}

function reportsNativeTabSize(): boolean {
  const chrome = /\bMacintosh\b.*\bChrome\/(\d+)/.exec(navigator.userAgent)
  return Number(chrome?.[1]) >= CHROME_NATIVE_CAPTURE_SIZE_VERSION
}

function windowCaptureError(track: MediaStreamTrack | undefined, sizes: WindowFrameSizes,
  videoFrame?: FrameSize): string | undefined {
  const settings = track?.getSettings() as DisplayTrackSettings | undefined
  if (settings?.displaySurface && settings.displaySurface !== "browser") return CHOOSE_NEW_TAB
  if (settings?.screenPixelRatio || reportsNativeTabSize()) {
    const capabilities = settings?.screenPixelRatio ? track?.getCapabilities() : undefined
    const width = capabilities?.width?.max
    const height = capabilities?.height?.max
    if (!width || !height) return "Chrome did not report the source tab size."
    const sourceError = frameSizeError({ width, height }, sizes)
    if (sourceError) return sourceError
  }
  return frameSizeError(videoFrame ?? settings, sizes)
}

async function waitForWindowFrame(track: MediaStreamTrack, sizes: WindowFrameSizes) {
  if (track.readyState === "ended") throw new Error("Tab sharing ended.")

  const preview = document.createElement("video")
  preview.muted = true
  const listeners = new AbortController()
  const options = { signal: listeners.signal }
  const frameReady = () => preview.readyState >= preview.HAVE_CURRENT_DATA
  const checkFrame = () => windowCaptureError(track, sizes, {
    width: preview.videoWidth, height: preview.videoHeight,
  })
  let deadline: number | undefined
  try {
    await new Promise<void>((resolve, reject) => {
      const onFrame = () => {
        if (frameReady() && !checkFrame()) resolve()
      }
      preview.addEventListener("loadeddata", onFrame, options)
      preview.addEventListener("resize", onFrame, options)
      track.addEventListener("configurationchange", onFrame, options)
      track.addEventListener("ended", () => reject(new Error("Tab sharing ended.")), options)
      deadline = setTimeout(() => {
        const mismatch = frameReady() ? checkFrame() : "No video frame arrived from the Chrome tab."
        if (mismatch) reject(new Error(mismatch))
        else resolve()
      }, WINDOW_FRAME_TIMEOUT_MS)
      preview.srcObject = new MediaStream([track])
      void preview.play().catch(reject)
    })
  } finally {
    clearTimeout(deadline)
    listeners.abort()
    preview.pause()
    preview.srcObject = null
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "The capture failed."
}

class RequestError extends Error {
  constructor(readonly status: number, message: string) {
    super(message)
  }
}

async function request(path: string, method = "GET", body?: BodyInit, keepalive = false): Promise<Response> {
  const response = await fetch(path, { method, body, keepalive, signal: AbortSignal.timeout(12000) })
  if (!response.ok) {
    const data: unknown = await response.json()
    throw new RequestError(response.status, isRecord(data) && typeof data.error === "string" ? data.error : "Request failed.")
  }
  return response
}

async function readJson<T>(path: string, method = "GET", body?: BodyInit): Promise<T> {
  const response = await request(path, method, body)
  const data: unknown = await response.json()
  return data as T
}

const number = (name: FieldId) => Number(controls[name].value)
const showStat = (id: StatId, value?: Stat) => { controls[id].textContent = String(value ?? "—") }
const unit = (value: Stat, label: string) => value == null ? "—" : value + " " + label
const pair = (first: Stat, second: Stat) => first != null && second != null ? first + " / " + second : undefined

function currentOptions(captureWindow?: WindowCapture): StreamOptions {
  const hasAudio = controls["send-audio"].checked
  const fps = captureWindow?.source === "kodi" ? captureWindow.size.fps : number("fps")
  const expectedSize = captureWindow?.size
  const videoBitsPerSecond = Math.round(number("video-mbps") * 1_000_000)
  const audioBitsPerSecond = hasAudio ? number("audio-kbps") * 1000 : 0
  const keyframeMs = number("keyframe-ms")
  const localMute = controls["mute-local"].checked
  const frameRate = { ideal: fps, max: fps }
  const { width, height } = captureSize()
  const video = expectedSize ? {
    frameRate, displaySurface: "browser",
    ...(reportsNativeTabSize()
      ? { width: { ideal: expectedSize.width }, height: { ideal: expectedSize.height } }
      : { resizeMode: "none" }),
  } :
    { frameRate, width: { max: width }, height: { max: height } }
  return {
    capture: {
      video,
      audio: hasAudio ? { suppressLocalAudioPlayback: localMute } : false,
      selfBrowserSurface: "exclude",
      monitorTypeSurfaces: "exclude",
    },
    recorder: {
      videoBitsPerSecond,
      ...(hasAudio && { audioBitsPerSecond }),
      videoKeyFrameIntervalDuration: keyframeMs,
    },
    chunkMs: number("chunk-ms"),
    server: {
      ...kodiDestination(), videoBitsPerSecond, audioBitsPerSecond, keyframeMs,
      segmentSeconds: number("segment-seconds"),
      playlistSize: number("playlist-size"),
      startBufferSeconds: number("start-buffer"),
    },
  }
}

function sourceUrl(value: string): URL {
  const scheme = value.match(/^[a-z][a-z\d+.-]*:/i)?.[0].toLowerCase()
  const hasPort = /^[^:/?#]+:\d+(?:[/?#]|$)/.test(value)
  const hasScheme = scheme === "http:" || scheme === "https:" || (scheme !== undefined && !hasPort)
  try {
    const url = new URL(hasScheme ? value : "https://" + value.replace(/^\/\//, ""))
    if (url.protocol === "https:" || url.protocol === "http:") return url
  } catch {
    throw new Error(INVALID_SOURCE_URL)
  }
  throw new Error(INVALID_SOURCE_URL)
}

async function savePreferences(preferences: PreferenceEdits) {
  if (!settings) return
  const revision = ++preferenceRevision
  const ids = Object.keys(preferences)
  for (const id of ids) latestPreferenceEdit.set(id, revision)
  const body = JSON.stringify({ editor: preferenceEditor, revision, preferences })
  const saved = await request("/api/settings", "POST", body, true).then(() => true, () => false)
  for (const id of ids) {
    if (latestPreferenceEdit.get(id) !== revision) continue
    if (saved) failedPreferenceEdits.delete(id)
    else failedPreferenceEdits.add(id)
  }
  const feedback = controls["settings-error"]
  feedback.textContent = "Could not save settings."
  feedback.hidden = failedPreferenceEdits.size === 0
}

function saveCapturePreference(id: FieldId) {
  const field = controls[id]
  const valid = field.checkValidity()
  if (id === "start-buffer") unsavedStartBuffer = !valid
  if (!valid) return
  if (id === "kodi-host") {
    const host = field.value.trim()
    if (validKodiHost(host)) void savePreferences({ [id]: host })
    return
  }
  const preferences: PreferenceEdits = { [id]: field.type === "checkbox" ? field.checked : Number(field.value) }
  if (unsavedStartBuffer && (id === "playlist-size" || id === "segment-seconds") && controls["start-buffer"].checkValidity()) {
    preferences["start-buffer"] = number("start-buffer")
    unsavedStartBuffer = false
  }
  void savePreferences(preferences)
}

function saveSourceAddress() {
  const input = controls["window-url"].value.trim()
  try {
    void savePreferences({ "window-url": input ? sourceUrl(input).href : "" })
  } catch {
    return
  }
}

function restoreSettings(config: ServerSettings) {
  const defaults = {
    "video-mbps": config.videoBitsPerSecond / 1_000_000,
    "audio-kbps": 192,
    "max-width": 1920,
    "max-height": 1080,
    "fps": 60,
    "match-kodi-display": false,
    "send-audio": true,
    "mute-local": true,
    "kodi-host": config.kodiHost,
    "kodi-port": config.kodiPort,
    "keyframe-ms": 2000,
    "chunk-ms": 500,
    "segment-seconds": config.hls.segmentSeconds,
    "playlist-size": config.hls.playlistSize,
    "start-buffer": config.hls.startBufferSeconds,
  }
  const saved = config.preferences ?? {}
  for (const id of FIELD_IDS) {
    const rule = config.numberRules[id]
    if (rule) {
      controls[id].min = String(rule.min)
      controls[id].max = String(rule.max)
      controls[id].step = String(rule.step)
    }
    const fallback = defaults[id]
    const value = saved[id]
    if (typeof fallback === "boolean") controls[id].checked = typeof value === "boolean" ? value : fallback
    else controls[id].value = String(typeof value === typeof fallback ? value : fallback)
  }
  controls["source-new"].checked = saved.source === "new"
  controls["source-existing"].checked = !controls["source-new"].checked
  if (typeof saved["window-url"] === "string") controls["window-url"].value = saved["window-url"]
  showStat("server-info", "Mac HTTP port " + config.httpPort + " · H.264/AAC stream copy")
}

function settingsChanged() {
  const options = currentOptions()
  showStat("destination", options.server.kodiHost + ":" + options.server.kodiPort)
  showStat("target", unit(options.recorder.videoBitsPerSecond / 1_000_000, "Mbps"))
  enableControls()
}

function estimatedMediaBytes(options: StreamOptions["server"]): number {
  const seconds = Math.max(options.segmentSeconds, options.keyframeMs / 1000)
  const liveAndRetained = options.playlistSize + (options.playlistSize + 1)
  return (liveAndRetained + 1) * seconds * (options.videoBitsPerSecond + options.audioBitsPerSecond) / 8
}

async function startCapture() {
  if (!settings || changing || session) return
  const useNewWindow = controls["source-new"].checked
  const captureWindow = useNewWindow ? matchingWindow() : undefined
  if (useNewWindow && !captureWindow) return
  if (!validateFields(FIELD_IDS)) return
  const options = currentOptions(captureWindow)
  if (estimatedMediaBytes(options.server) > settings.maxMediaBytes) {
    show("The estimated HLS memory use is too high. Reduce the bitrate or window size.", "error")
    controls["playlist-size"].closest("details")?.setAttribute("open", "")
    return
  }
  if (!validKodiHost(options.server.kodiHost)) {
    show("Enter a local IPv4 address for Kodi.", "error")
    controls["kodi-host"].closest("details")?.setAttribute("open", "")
    controls["kodi-host"].focus()
    return
  }
  changing = true
  enableControls()
  let captured: MediaStream | undefined
  try {
    const mimeType = typeof MediaRecorder !== "undefined" &&
      MIME_TYPES.find(type => MediaRecorder.isTypeSupported(type))
    if (!mimeType || !navigator.mediaDevices?.getDisplayMedia) {
      throw new Error("Open this page in Chrome with H.264 and AAC recording support.")
    }
    const windowFrameSizes = captureWindow && allowedWindowFrameSizes(captureWindow.size, mimeType)
    show("Choose a Chrome tab in the sharing dialog.")
    captured = await navigator.mediaDevices.getDisplayMedia(options.capture)
    const videoTrack = captured.getVideoTracks()[0]
    if (!videoTrack) throw new Error("Chrome did not provide a video track.")
    if (videoTrack.getSettings().displaySurface !== "browser") {
      throw new Error(useNewWindow ? CHOOSE_NEW_TAB : "Choose a tab under Chrome Tab.")
    }
    if (windowFrameSizes) {
      show("Waiting for the Chrome tab video…")
      await waitForWindowFrame(videoTrack, windowFrameSizes)
    }
    if (options.capture.audio && !captured.getAudioTracks().length) {
      throw new Error("Start again and enable tab audio in the sharing dialog.")
    }
    const recorder = new MediaRecorder(captured, { mimeType, ...options.recorder })
    const { id } = await readJson<{ id: string }>("/api/session", "POST", JSON.stringify(options.server))
    const active: CaptureSession = {
      path: "/api/session/" + id,
      captured,
      recorder,
      sending: Promise.resolve(),
      maxChunkBytes: settings.maxChunkBytes,
      queuedBytes: 0,
      uploadFailures: 0,
      options,
      mimeType,
      windowFrameSizes,
    }
    session = active
    for (const id of STAT_IDS) showStat(id)
    recorder.addEventListener("dataavailable", event => queueChunk(active, event.data))
    recorder.addEventListener("error", event => {
      if (session === active) stopCapture("error" in event ? errorMessage(event.error) : "Chrome stopped recording.", "error")
    })
    videoTrack.addEventListener("ended", () => {
      if (session === active) stopCapture(captureEndMessage(active, "Tab sharing ended."))
    }, { once: true })
    if (videoTrack.readyState === "ended") throw new Error("Tab sharing ended.")
    watchWindowSize(active, videoTrack)
    recorder.start(options.chunkMs)
    updateCaptureStats(active)
    active.timer = setInterval(() => refresh(active), 1000)
    show("Building the HLS buffer…")
  } catch (error) {
    if (session) {
      await stopCapture(errorMessage(error), "error")
    } else {
      captured?.getTracks().forEach(track => track.stop())
      if (error instanceof Error && error.name === "NotAllowedError") show("Tab sharing was canceled.")
      else show(errorMessage(error), "error")
    }
  } finally {
    changing = false
    enableControls()
  }
}

function watchWindowSize(active: CaptureSession, track: MediaStreamTrack) {
  if (!active.windowFrameSizes) return
  const mismatch = activeWindowCaptureError(active)
  if (mismatch) throw new Error(mismatch)
  track.addEventListener("configurationchange", () => {
    if (session !== active) return
    const changed = activeWindowCaptureError(active)
    if (changed) void stopCapture("Capture stopped. " + changed, "error")
  })
}

function activeWindowCaptureError(active: CaptureSession): string | undefined {
  const sizes = active.windowFrameSizes
  if (sizes) return windowCaptureError(active.captured.getVideoTracks()[0], sizes)
}

function queueChunk(active: CaptureSession, data: Blob) {
  if (session !== active || !data.size) return
  const mismatch = activeWindowCaptureError(active)
  if (mismatch) {
    stopCapture("Capture stopped. " + mismatch, "error")
    return
  }
  active.queuedBytes += data.size
  if (active.queuedBytes > MAX_QUEUED_BYTES) {
    stopCapture("The capture queue filled up. Start again to resume.", "error")
    return
  }
  active.sending = active.sending.then(async () => {
    const limit = active.maxChunkBytes
    for (let offset = 0; offset < data.size && session === active; offset += limit) {
      const part = data.size <= limit ? data : data.slice(offset, offset + limit)
      await request(active.path + "/data", "POST", part)
    }
  }).catch(error => {
    if (session === active) {
      active.uploadFailures++
      showStat("upload-errors", active.uploadFailures + " in browser")
      stopCapture(errorMessage(error), "error")
    }
  }).finally(() => {
    active.queuedBytes -= data.size
  })
}

const resolution = (info?: { width?: number; height?: number } | null) => info?.width && info.height ? info.width + " × " + info.height : undefined
const join = (...values: (Stat | false)[]) => values.filter(value => value != null && value !== "" && value !== false && value !== "—").join(" · ") || undefined
const mb = (bytes?: number | null) => bytes == null ? undefined : (bytes / 1_000_000).toFixed(2) + " MB"

function updateCaptureStats(active: CaptureSession) {
  const video = active.captured.getVideoTracks()[0]?.getSettings?.()
  const audio = active.captured.getAudioTracks()[0]?.getSettings?.()
  const videoSize = resolution(video)
  active.lastVideoSize = videoSize ?? active.lastVideoSize
  showStat("captured-video", join(videoSize, video?.frameRate ? unit(video.frameRate, "FPS") : undefined, video?.displaySurface))
  showStat("captured-audio", join(audio?.sampleRate && unit(audio.sampleRate, "Hz"), audio?.channelCount && unit(audio.channelCount, "ch")))
  const suppression = (audio as (MediaTrackSettings & { suppressLocalAudioPlayback?: boolean }) | undefined)?.suppressLocalAudioPlayback
  const requested = active.options.capture.audio && active.options.capture.audio.suppressLocalAudioPlayback
  const localPlayback = suppression === true ? "Muted" : suppression === false ? "Playing locally" :
    requested ? "Mute requested" : undefined
  showStat("local-audio", localPlayback)
  showStat("recorder-format", active.recorder.mimeType || active.mimeType)
  showStat("recorder-targets", join(
    active.recorder.videoBitsPerSecond && unit(active.recorder.videoBitsPerSecond / 1_000_000, "Mbps video"),
    active.recorder.audioBitsPerSecond && unit(active.recorder.audioBitsPerSecond / 1000, "kbps audio"),
  ))
  showStat("queued", mb(active.queuedBytes))
}

function updateStreamStats(state: StreamStatus, active: CaptureSession) {
  const sample: SegmentSample = state.latest ?? {}
  const video = sample.video
  const audio = sample.audio
  const transfer: Transfer = state.transfer ?? {}
  showStat("bitrate", unit(state.averageMbps, "Mbps"))
  showStat("measured-fps", unit(sample.measuredFps, "FPS"))
  showStat("window-size", join(state.bufferSeconds != null ? unit(state.bufferSeconds, "s") : undefined, state.segmentCount != null ? unit(state.segmentCount, "segments") : undefined))
  showStat("peak-rate", unit(state.peakSegmentMbps, "Mbps"))
  showStat("segment", join(sample.segment, sample.sampleSeconds && unit(sample.sampleSeconds, "s")))
  showStat("video-format", join(video?.codec_name, resolution(video), video?.profile, video?.pix_fmt))
  showStat("audio-format", join(audio?.codec_name, audio?.sample_rate && unit(audio.sample_rate, "Hz"), audio?.channel_layout || unit(audio?.channels, "ch")))
  showStat("rates", sample.videoMbps == null ? undefined :
    [sample.videoMbps, sample.audioMbps, sample.overheadMbps].join(" / ") + " Mbps")
  showStat("frame-count", pair(sample.videoFrames, sample.keyFrames))
  showStat("audio-packets", sample.audioPackets)
  showStat("frame-gap", unit(sample.maxVideoGapMs, "ms"))
  showStat("gap-count", sample.longVideoGaps)
  showStat("corrupt", pair(sample.corruptPackets, sample.demuxWarnings))
  showStat("ingested", join(mb(transfer.ingestedBytes), transfer.ingestedChunks != null && unit(transfer.ingestedChunks, "chunks") || undefined))
  showStat("upload-errors", transfer.uploadErrors == null ? undefined :
    transfer.uploadErrors + " server / " + active.uploadFailures + " browser")
  showStat("delivered", join(transfer.segmentsServed, mb(transfer.bytesServed)))
  showStat("delivery-errors", pair(transfer.missingSegments, transfer.interruptedSegments))
}

function stopMonitoring(active: CaptureSession) {
  clearInterval(active.monitor?.timer)
  active.monitor = undefined
}

async function refreshKodi(active: CaptureSession, monitor: PlaybackMonitor) {
  if (session !== active || active.monitor !== monitor || monitor.polling) return
  monitor.polling = true
  let playback: Playback | null
  try {
    playback = (await readJson<{ playback: Playback | null }>(active.path + "/kodi")).playback
  } catch {
    playback = null
  } finally {
    monitor.polling = false
  }
  if (session !== active || active.monitor !== monitor) return
  if (playback?.speed == null) show("Kodi playback is unconfirmed for this stream.")
  else show(playback.speed === 0 ? "Paused on Kodi." : "Playing on Kodi.")
  const time = playback?.time
  const position = time && [time.hours, time.minutes, time.seconds].map(value => String(value || 0).padStart(2, "0")).join(":")
  showStat("kodi-state", playback ? "Speed " + playback.speed + "×" : "No data for this stream")
  showStat("kodi-position", join(position, playback?.cachePercent != null && playback.cachePercent + "% cache" || undefined))
  showStat("kodi-video", join(resolution(playback?.video), playback?.fps && unit(playback.fps, "FPS"), playback?.videoDecoder || playback?.video?.codec))
  showStat("kodi-audio", join(playback?.audioDecoder || playback?.audio?.codec, playback?.audioSampleRate && unit(playback.audioSampleRate, "Hz"), playback?.audioLayout || unit(playback?.audio?.channels, "ch")))
}

async function refresh(active: CaptureSession) {
  if (session !== active || active.polling) return
  active.polling = true
  try {
    const state = await readJson<StreamStatus>(active.path)
    if (session !== active) return
    if (state.error) {
      await stopCapture(state.error, "error")
      return
    }
    updateCaptureStats(active)
    updateStreamStats(state, active)
    active.ready = state.ready
    if (state.ready && !active.playAttempted) {
      await playOnKodi()
    }
    enableControls()
  } catch (error) {
    if (session === active) await stopCapture(errorMessage(error), "error")
  } finally {
    active.polling = false
  }
}

async function playOnKodi() {
  const active = session
  if (!active?.ready || active.connecting) return
  stopMonitoring(active)
  active.playAttempted = true
  active.connecting = true
  enableControls()
  show("Opening the stream in Kodi…")
  try {
    await request(active.path + "/play", "POST")
    if (session === active) {
      show("Waiting for Kodi to confirm playback…")
      const monitor: PlaybackMonitor = { polling: false }
      active.monitor = monitor
      monitor.timer = setInterval(() => refreshKodi(active, monitor), 5000)
      void refreshKodi(active, monitor)
    }
  } catch (error) {
    if (session !== active) return
    if (error instanceof RequestError && error.status === 409) {
      active.ready = false
      active.playAttempted = false
      show("Building the HLS buffer…")
    } else {
      show(errorMessage(error), "error")
    }
  } finally {
    active.connecting = false
    enableControls()
  }
}

function captureEndMessage(active: CaptureSession, reason: string): string {
  const size = resolution(active.captured.getVideoTracks()[0]?.getSettings()) ?? active.lastVideoSize
  return size ? reason + " Last measured: " + size + "." : reason
}

async function stopCapture(message?: string, tone = "normal", keepalive = false) {
  const active = session
  if (!active) return
  const feedback = message ?? captureEndMessage(active, "Capture stopped.")
  session = undefined
  changing = true
  clearInterval(active.timer)
  stopMonitoring(active)
  if (active.recorder.state !== "inactive") active.recorder.stop()
  active.captured.getTracks().forEach(track => track.stop())
  showStat("kodi-state", "Capture stopped")
  for (const id of ["kodi-position", "kodi-video", "kodi-audio"] as const) showStat(id)
  showStat("captured-video")
  showStat("captured-audio")
  showStat("local-audio", "Capture released")
  showStat("recorder-format")
  showStat("recorder-targets")
  showStat("queued", mb(0))
  show(feedback, tone)
  enableControls()
  try {
    await request(active.path + "/stop", "POST", undefined, keepalive)
  } catch (error) {
    if (!keepalive) show(feedback + " " + errorMessage(error), "error")
  } finally {
    changing = false
    enableControls()
  }
}

async function initialize() {
  try {
    const config = await readJson<ServerSettings>("/api/settings")
    if (!config.hls || !config.numberRules || !Array.isArray(config.kodiRanges) || !Number.isSafeInteger(config.maxChunkBytes) || config.maxChunkBytes <= 0 ||
        !Number.isSafeInteger(config.maxMediaBytes) || config.maxMediaBytes <= 0) {
      throw new Error("Restart the local server and reload this page to use the new dashboard.")
    }
    settings = config
    restoreSettings(config)
    settingsChanged()
    show("Ready to share.")
    void loadKodiDisplay()
  } catch (error) {
    show(errorMessage(error), "error")
  } finally {
    enableControls()
  }
}

for (const id of FIELD_IDS) {
  controls[id].addEventListener("input", () => {
    if (id === "match-kodi-display") {
      openedWindow = undefined
      void loadKodiDisplay()
    }
    settingsChanged()
    saveCapturePreference(id)
  })
}
for (const id of ["source-existing", "source-new"] as const) {
  controls[id].addEventListener("change", () => {
    sourceChanged()
    void loadKodiDisplay()
    void savePreferences({ source: controls["source-new"].checked ? "new" : "existing" })
  })
}
for (const id of ["kodi-host", "kodi-port"] as const) {
  controls[id].addEventListener("change", loadKodiDisplay)
}
controls["retry-kodi-display"].addEventListener("click", () => {
  if (currentDisplayLookup()?.state !== "error") return
  displayLookup = undefined
  void loadKodiDisplay()
})
controls["window-url"].addEventListener("input", () => {
  sourceChanged()
  saveSourceAddress()
})
controls["open-window"].addEventListener("click", openSourceWindow)
controls.start.addEventListener("click", startCapture)
controls.stop.addEventListener("click", () => stopCapture())
controls.play.addEventListener("click", playOnKodi)
addEventListener("pagehide", () => stopCapture("Capture ended.", "normal", true))
initialize()
