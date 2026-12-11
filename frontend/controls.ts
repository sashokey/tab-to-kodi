type Stat = string | number | null | undefined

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

function show(message: string, tone = "normal") {
  controls.status.textContent = message
  if (controls.status.dataset) controls.status.dataset.tone = tone
}

function captureSize(): FrameSize {
  return { width: number("max-width"), height: number("max-height") }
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

function validateFields(ids: readonly FieldId[]): boolean {
  const invalid = ids.find(id => controls[id].reportValidity() === false)
  if (!invalid) return true
  show("Check the value for " + invalid.replaceAll("-", " ") + ".", "error")
  controls[invalid].closest("details")?.setAttribute("open", "")
  return false
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "The capture failed."
}

const number = (name: FieldId) => Number(controls[name].value)
const showStat = (id: StatId, value?: Stat) => { controls[id].textContent = String(value ?? "—") }
const unit = (value: Stat, label: string) => value == null ? "—" : value + " " + label

const resolution = (info?: { width?: number; height?: number } | null) => info?.width && info.height ? info.width + " × " + info.height : undefined
