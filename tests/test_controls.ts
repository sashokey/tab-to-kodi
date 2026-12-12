import * as assert from "node:assert/strict"
import { execFileSync } from "node:child_process"
import * as fs from "node:fs"
import { test } from "node:test"
import * as vm from "node:vm"

const defaults = JSON.parse(execFileSync("python3", ["-B", "tests/controls_config.py"], { encoding: "utf8" })) as Record<string, unknown>
const pageMarkup = fs.readFileSync("backend/index.html", "utf8")
const sourceFile = process.env.TAB_TO_KODI_WEB_JS
const validations = new Map<string, { status: number; body: string }>()

function preflight(input: string) {
  let result = validations.get(input)
  if (!result) {
    const raw = execFileSync("python3", ["-B", "tests/controls_config.py", "check"], { input, encoding: "utf8" })
    result = JSON.parse(raw) as { status: number; body: string }
    validations.set(input, result)
  }
  return new Response(result.body || null, { status: result.status })
}
const wait = () => new Promise<void>(resolve => setImmediate(resolve))

type Callback = () => Promise<void> | void
type DisplayMode = { width: number; height: number; fps: number }
type KodiDestination = { kodiHost: string; kodiPort: number }
type CaptureRequest = {
  monitorTypeSurfaces?: string
  audio: false | { suppressLocalAudioPlayback: boolean }
  video: { frameRate: { ideal: number; max: number }; width?: { ideal?: number; max?: number }; height?: { ideal?: number; max?: number }; resizeMode?: string }
}

class Element {
  readonly dataset: Record<string, string> = {}
  disabled = false
  checked = false
  hidden = false
  value = ""
  textContent = ""
  min = ""
  max = ""
  step = ""
  required = false
  validationMessage = ""
  readonly type: string
  private readonly callbacks = new Map<string, Callback>()

  constructor(type = "text") { this.type = type }

  checkValidity() {
    if (this.disabled) return true
    if (this.validationMessage) return false
    if (!this.value) return !this.required
    if (this.type !== "number") return true
    const n = Number(this.value)
    if (!Number.isFinite(n) || (this.min && n < Number(this.min)) || (this.max && n > Number(this.max))) return false
    if (this.step === "any") return true
    const steps = (n - Number(this.min)) / Number(this.step || 1)
    return Math.abs(steps - Math.round(steps)) < 1e-8
  }
  setCustomValidity(message: string) { this.validationMessage = message }
  reportValidity() { return this.checkValidity() }
  focus() {}
  closest() { return null }

  addEventListener(name: string, callback: Callback) {
    this.callbacks.set(name, callback)
  }

  async fire(name: string) {
    const callback = this.callbacks.get(name)
    assert.ok(callback, "Missing " + name + " listener")
    await callback()
  }

  click() {
    return this.fire("click")
  }
}

const captureId = "a".repeat(32)
const capturePath = "/api/session/" + captureId

function page({ sessionId = captureId, overrideStatus = {} as Record<string, unknown>, maxChunkBytes = 24 * 1024 * 1024, surface = "browser", includeAudio = true, legacyServer = false, popupBlocked = false, devicePixelRatio = 1,
  displayScale = 1, userAgent = "Chrome/156.0.0.0", deliversVideo = true, supportsAvc3 = false,
  overrideSettings = {} as Record<string, unknown>, upload = async () => {},
  checkSettings = preflight, recorderAvailable = (): boolean => true,
  stopFailure = "", firstPlayStatus = 502, retryFailure = false, playDelay = Promise.resolve(),
  readPlayback = async (): Promise<unknown> => ({ fps: "59.940", speed: 1, cachePercent: 100 }),
  readDisplay = async (_destination: KodiDestination): Promise<DisplayMode | null> =>
    ({ width: 1920, height: 1080, fps: 59.94006 }),
  createSession = async () => {}, chooseTab = async () => {}, renderCaptureStats = true,
  preferences = {} as Record<string, unknown>,
  save = async (_changes: Record<string, unknown>) => true,
} = {}) {
  assert.ok(sourceFile && fs.existsSync(sourceFile), "The compiled capture page does not exist")
  const controls = new Map<string, Element>()
  const requests: { url: string; options: RequestInit }[] = []
  const recorderStarts: number[] = []
  const recorderOptions: MediaRecorderOptions[] = []
  const activation = { isActive: true }
  let now = 1000
  const tracks: { stop(): void; addEventListener(): void }[] = []
  const captureOptions: CaptureRequest[] = []
  const openRequests: { url: string; target: string; features: string }[] = []
  const navigations: string[] = []
  const popupAddress = new Element()
  const popupForm = new EventTarget()
  let frameSize = { width: 1920, height: 1018 }
  let nativeSize: typeof frameSize | undefined
  let nextTimer = 0
  const timers = new Map<number, Callback>()
  const pageEvents = new Map<string, Callback>()
  function runTimers() {
    for (const [id, callback] of [...timers]) {
      if (timers.delete(id)) void callback()
    }
  }
  let stoppedTracks = 0
  let playCount = 0
  let poll: Callback | undefined
  let pollKodi: Callback | undefined
  const getElement = (id: string) => {
    let element = controls.get(id)
    if (!element) {
      const markup = pageMarkup.match(new RegExp('<input id="' + id + '"[^>]*>'))?.[0] ?? ""
      element = new Element(markup.match(/type="([^"]+)"/)?.[1])
      element.required = markup.includes(" required")
      controls.set(id, element)
    }
    return element
  }
  tracks.push({ stop() { stoppedTracks++ }, addEventListener() {} })
  if (includeAudio) tracks.push({ stop() { stoppedTracks++ }, addEventListener() {} })
  const videoEvents = new EventTarget()
  const videoTrack = {
    ...tracks[0],
    addEventListener: videoEvents.addEventListener.bind(videoEvents),
    getSettings: () => ({ ...frameSize, displaySurface: surface, screenPixelRatio: nativeSize && devicePixelRatio }),
    getCapabilities: () => ({ width: { max: nativeSize?.width }, height: { max: nativeSize?.height } }),
  }
  const stream = {
    getTracks: () => tracks,
    getVideoTracks: () => [videoTrack],
    getAudioTracks: () => tracks.slice(1),
  }
  const preview = Object.assign(new EventTarget(), {
    muted: false, srcObject: null as object | null, videoWidth: 0, videoHeight: 0,
    readyState: 0, HAVE_CURRENT_DATA: 2,
    async play() {
      if (deliversVideo) deliverFrame(frameSize.width, frameSize.height)
    },
    pause() {},
  })
  function deliverFrame(width: number, height: number) {
    const eventName = preview.readyState === 0 ? "loadeddata" : "resize"
    preview.readyState = preview.HAVE_CURRENT_DATA
    preview.videoWidth = width
    preview.videoHeight = height
    preview.dispatchEvent(new Event(eventName))
  }
  let recorder: Recorder | undefined
  class Recorder {
    state: RecordingState
    dataavailable?: (event: { data: Blob }) => void

    static isTypeSupported(mimeType: string) {
      if (!recorderAvailable()) return false
      return mimeType.includes("avc1,mp4a.40.2") || (supportsAvc3 && mimeType.includes("avc3,mp4a.40.2"))
    }
    constructor(recorded: typeof stream, options: MediaRecorderOptions) {
      assert.equal(recorded, stream)
      recorderOptions.push(options)
      recorder = this
      this.state = "inactive"
    }
    addEventListener(event: string, callback: (event: { data: Blob }) => void) {
      if (event === "dataavailable") this.dataavailable = callback
    }
    start(interval: number) {
      recorderStarts.push(interval)
      this.state = "recording"
    }
    stop() {
      this.state = "inactive"
    }
  }
  const ok = (data: unknown) => new Response(JSON.stringify(data))
  const fetch = async (url: string, options: RequestInit) => {
    requests.push({ url, options })
    switch (url) {
      case "/api/settings":
        if (legacyServer) return ok({ videoBitsPerSecond: 20_000_000, kodiAddress: "127.0.0.1:9090" })
        if (options.method === "POST") {
          assert.ok(typeof options.body === "string")
          const body = JSON.parse(options.body) as { preferences?: Record<string, unknown> }
          const changes = body.preferences ?? body
          if (!await save(changes)) return new Response(JSON.stringify({ error: "Could not save settings." }), { status: 500 })
          Object.assign(preferences, changes)
          return new Response(null, { status: 204 })
        }
        return ok({ ...defaults, maxChunkBytes, preferences, ...overrideSettings })
      case "/api/display-scale": return ok({ scale: displayScale })
      case "/api/kodi-display": {
        const mode = await readDisplay(JSON.parse(String(options.body)))
        return mode ? ok(mode) : new Response(JSON.stringify({ error: "Kodi did not answer." }), { status: 502 })
      }
      case "/api/session/check": return checkSettings(String(options.body))
      case "/api/session":
        await createSession()
        return ok({ id: sessionId })
      case capturePath: return ok({
        ready: true, averageMbps: 17.5, bufferSeconds: 6, targetSeconds: 4, segmentCount: 3,
        latest: { segment: "segment-000002.ts", sampleSeconds: 2, ageSeconds: 1.25 },
        transfer: { ingestedBytes: 12000000, ingestedChunks: 14, uploadErrors: 0,
          segmentsServed: 4, bytesServed: 9000000, missingSegments: 0, interruptedSegments: 0 },
        ...overrideStatus,
      })
      case capturePath + "/kodi": return ok({ playback: await readPlayback() })
      case capturePath + "/data": await upload(); return new Response(null, { status: 204 })
      case capturePath + "/stop": return stopFailure
        ? new Response(JSON.stringify({ error: stopFailure }), { status: 500 })
        : new Response(null, { status: 204 })
      case capturePath + "/play":
        playCount++
        await playDelay
        if (playCount === 1 && firstPlayStatus === 409) {
          return new Response(JSON.stringify({ error: "Waiting for enough HLS video to start." }), { status: 409 })
        }
        if ((playCount === 1 && firstPlayStatus === 502) || (retryFailure && playCount > 1)) return new Response(JSON.stringify({ error: "Kodi is offline." }), { status: 502 })
        return new Response(null, { status: 204 })
      default: throw new Error("Unexpected request " + url)
    }
  }
  const context = vm.createContext({
    document: { getElementById: getElement, createElement: () => preview },
    URL,
    window: {
      devicePixelRatio,
      screen: { availLeft: -1600, availTop: 24 },
      open(url: string, target: string, features: string) {
        openRequests.push({ url, target, features })
        if (popupBlocked) return null
        const popup = {
          opener: {} as object | null,
          document: {
            documentElement: { style: {} },
            body: { append() {} },
            createElement: () => Object.assign(popupForm, { elements: { namedItem: () => popupAddress } }),
          },
          location: { replace(destination: string) {
            assert.equal(popup.opener, null)
            navigations.push(destination)
          } },
        }
        return popup
      },
    },
    navigator: { userAgent, userActivation: activation, mediaDevices: { getDisplayMedia: async (options: CaptureRequest) => {
      captureOptions.push(options)
      await chooseTab()
      return stream
    } } },
    MediaRecorder: Recorder,
    MediaStream: class { constructor(readonly videoTracks: typeof videoTrack[]) {} },
    AbortController,
    performance: { now: () => now },
    crypto,
    fetch,
    setInterval(callback: Callback, period: number) {
      if (period === 1000) poll = callback
      if (period === 5000) pollKodi = callback
      return period
    },
    clearInterval() {},
    setTimeout(callback: Callback) { timers.set(++nextTimer, callback); return nextTimer },
    clearTimeout(id: number) { timers.delete(id) },
    addEventListener(name: string, callback: Callback) { pageEvents.set(name, callback) },
    AbortSignal,
    Blob,
  })
  vm.runInContext(fs.readFileSync(sourceFile, "utf8"), context)
  if (!renderCaptureStats) vm.runInContext("Dashboard.updateCaptureStats = () => {}", context)
  return {
    controls: getElement, requests, captureOptions, recorderStarts, recorderOptions, openRequests, navigations,
    popupAddress, submitPopup: () => popupForm.dispatchEvent(new Event("submit", { cancelable: true })),
    advanceTime(milliseconds: number) { now += milliseconds },
    setFrameSize(width: number, height: number) { frameSize = { width, height } },
    setNativeSize(width: number, height: number) {
      nativeSize = { width, height }
      videoEvents.dispatchEvent(new Event("configurationchange"))
    },
    deliverFrame,
    setUserActivation(active: boolean) { activation.isActive = active },
    expireFrameWait: runTimers, runTimers,
    hide: () => pageEvents.get("pagehide")?.(),
    endSharing() {
      frameSize = { width: 0, height: 0 }
      videoEvents.dispatchEvent(new Event("ended"))
    },
    previewAttached: () => preview.srcObject !== null,
    tickKodi: () => {
      assert.ok(pollKodi)
      return pollKodi()
    },
    tick: () => {
      assert.ok(poll)
      return poll()
    },
    emit: (data: Blob) => {
      const listener = recorder?.dataavailable
      assert.ok(listener)
      listener({ data })
    },
    get stoppedTracks() { return stoppedTracks },
  }
}

test("Edits are saved by the app and restored in a fresh page without starting a capture", async () => {
  const preferences: Record<string, unknown> = {}
  const ui = page({ preferences })
  await wait()
  ui.controls("video-mbps").value = "24.5"
  await ui.controls("video-mbps").fire("input")
  ui.controls("send-audio").checked = false
  await ui.controls("send-audio").fire("input")
  ui.controls("source-new").checked = true
  await ui.controls("source-new").fire("change")
  ui.controls("window-url").value = "https://example.test/video"
  await ui.controls("window-url").fire("input")
  ui.controls("max-width").value = "1280"
  await ui.controls("max-width").fire("input")
  ui.controls("max-height").value = "720"
  await ui.controls("max-height").fire("input")
  ui.runTimers()
  await wait()

  assert.equal(ui.requests.filter(request => request.url === "/api/session").length, 0)
  assert.deepEqual(preferences, { "video-mbps": 24.5, "send-audio": false, source: "new",
    "window-url": "https://example.test/video", "max-width": 1280, "max-height": 720 })
  const reopened = page({ preferences })
  await wait()
  assert.equal(reopened.controls("video-mbps").value, "24.5")
  assert.equal(reopened.controls("send-audio").checked, false)
  assert.equal(reopened.controls("source-new").checked, true)
  assert.equal(reopened.controls("window-url").value, "https://example.test/video")
  assert.equal(reopened.controls("max-width").value, "1280")
  assert.equal(reopened.controls("max-height").value, "720")
  assert.equal(reopened.controls("start").disabled, true)
})

test("Rapid edits are dispatched even while an earlier save is awaiting a reply", async () => {
  let release = () => {}
  const firstSave = new Promise<boolean>(resolve => { release = () => resolve(true) })
  const ui = page({ save: changes => "video-mbps" in changes ? firstSave : Promise.resolve(true) })
  await wait()
  try {
    ui.controls("video-mbps").value = "24"
    await ui.controls("video-mbps").fire("input")
    ui.controls("fps").value = "30"
    await ui.controls("fps").fire("input")
    assert.equal(ui.requests.filter(request => request.options.method === "POST").length, 2)
    assert.ok(ui.requests.filter(request => request.options.method === "POST").every(request => request.options.keepalive))
  } finally {
    release()
  }
})

test("Changing the playlist size saves a start buffer that becomes valid", async () => {
  const preferences = { "segment-seconds": 1, "playlist-size": 3 }
  const ui = page({ preferences })
  await wait()
  ui.controls("start-buffer").value = "3.5"
  await ui.controls("start-buffer").fire("input")
  await wait()
  assert.deepEqual(preferences, { "segment-seconds": 1, "playlist-size": 3 })
  ui.controls("playlist-size").value = "4"
  await ui.controls("playlist-size").fire("input")
  await wait()
  assert.deepEqual(preferences, { "segment-seconds": 1, "playlist-size": 4, "start-buffer": 3.5 })
})

test("Typing a source address saves only the finished URL", async () => {
  const saved: unknown[] = []
  const ui = page({ save: async edit => { saved.push(edit["window-url"]); return true } })
  await wait()
  const field = ui.controls("window-url")
  for (const character of "https://example.test/video") {
    field.value += character
    await field.fire("input")
  }
  assert.equal(saved.length, 0)
  ui.runTimers()
  await wait()
  assert.deepEqual(saved, ["https://example.test/video"])
})

test("Page hide flushes the latest URL once and drops invalid intermediate input", async () => {
  const saved: unknown[] = []
  const ui = page({ save: async edit => { saved.push(edit["window-url"]); return true } })
  await wait()
  const field = ui.controls("window-url")
  for (const input of ["example", "https://"]) {
    field.value = input
    await field.fire("input")
  }
  ui.runTimers()
  assert.deepEqual(saved, [])
  field.value = "example.test/video"
  await field.fire("input")
  await ui.hide()
  assert.deepEqual(saved, ["https://example.test/video"])
  ui.runTimers()
  assert.equal(saved.length, 1)
  assert.equal(ui.requests.at(-1)?.options.keepalive, true)
})

test("Source URLs are saved in the form Chrome opens", async () => {
  const preferences: Record<string, unknown> = {}
  const ui = page({ preferences })
  await wait()
  ui.controls("window-url").value = "https:example.test/video"
  await ui.controls("window-url").fire("input")
  ui.runTimers()
  await wait()
  assert.equal(preferences["window-url"], "https://example.test/video")
})

test("A public Kodi address cannot be saved or start capture", async () => {
  const preferences: Record<string, unknown> = {}
  const ui = page({ preferences })
  await wait()
  const host = ui.controls("kodi-host")
  host.value = "8.8.8.8"
  await host.fire("input")
  await ui.controls("start").click()
  assert.equal(preferences["kodi-host"], undefined)
  assert.equal(ui.captureOptions.length, 0)
  assert.match(ui.controls("status").textContent, /local IPv4 address/)

  host.value = "192.168.1.7"
  await host.fire("input")
  await wait()
  assert.equal(preferences["kodi-host"], "192.168.1.7")
})

test("A successful edit keeps an unrelated save error visible", async () => {
  const ui = page({ save: async changes => !("video-mbps" in changes) || changes["video-mbps"] === 25 })
  await wait()
  ui.controls("video-mbps").value = "24"
  await ui.controls("video-mbps").fire("input")
  await wait()
  assert.equal(ui.controls("settings-error").hidden, false)
  ui.controls("fps").value = "30"
  await ui.controls("fps").fire("input")
  await wait()
  assert.equal(ui.controls("settings-error").hidden, false)
  ui.controls("video-mbps").value = "25"
  await ui.controls("video-mbps").fire("input")
  await wait()
  assert.equal(ui.controls("settings-error").hidden, true)
})

test("Start captures tab audio, sends ordered MP4, and allows Kodi to retry", async () => {
  const ui = page()
  await wait()
  assert.equal(ui.controls("start").disabled, false)
  assert.equal(ui.controls("window-fields").hidden, true)
  ui.controls("video-mbps").value = "24"
  await ui.controls("start").click()
  const audio = ui.captureOptions[0].audio
  assert.ok(audio)
  assert.equal(audio.suppressLocalAudioPlayback, true)
  assert.equal(ui.captureOptions[0].video.frameRate.ideal, 60)
  assert.match(ui.recorderOptions[0].mimeType ?? "", /avc1,mp4a\.40\.2/)
  assert.equal(ui.recorderOptions[0].videoBitsPerSecond, 24_000_000)
  assert.deepEqual(ui.recorderStarts, [500])
  const first = new Blob(["first"])
  const second = new Blob(["second"])
  ui.emit(first)
  ui.emit(second)
  await wait()
  assert.deepEqual(ui.requests.filter(request => request.url.endsWith("/data"))
    .map(request => request.options.body), [first, second])
  await ui.tick()
  assert.match(ui.controls("status").textContent, /Kodi is offline/)
  assert.match(ui.controls("bitrate").textContent, /17\.5/)
  assert.match(ui.controls("captured-video").textContent, /1920 × 1018/)
  assert.match(ui.controls("window-size").textContent, /6 s.*3 segments.*4 s/)
  assert.match(ui.controls("segment").textContent, /segment-000002\.ts.*2 s/)
  assert.match(ui.controls("segment-age").textContent, /1\.25 s ago/)
  assert.match(ui.controls("ingested").textContent, /12\.00 MB.*14 chunks/)
  assert.match(ui.controls("delivered").textContent, /4.*9\.00 MB/)
  assert.equal(ui.controls("delivery-errors").textContent, "0 / 0")
  const body = ui.requests.find(request => request.url === "/api/session")?.options.body
  assert.ok(typeof body === "string")
  const configured: unknown = JSON.parse(body)
  assert.ok(configured && typeof configured === "object" && "kodiPort" in configured && "segmentSeconds" in configured)
  assert.equal(configured.kodiPort, 9090)
  assert.equal(configured.segmentSeconds, 1.8)
  assert.ok("fps" in configured)
  assert.equal(configured.fps, 60)
  assert.equal(ui.controls("play").disabled, false)
  await ui.controls("play").click()
  await wait()
  assert.match(ui.controls("status").textContent, /Playing/)
  assert.match(ui.controls("kodi-video").textContent, /59\.940 FPS/)
  assert.match(ui.controls("kodi-state").textContent, /Speed 1×/)
  assert.equal(ui.controls("destination").textContent, "127.0.0.1:9090")
  await ui.controls("stop").click()
  assert.equal(ui.stoppedTracks, 2)
  assert.ok(ui.requests.some(request => request.url.endsWith("/stop")))
  assert.equal(ui.controls("kodi-position").textContent, "—")
  assert.equal(ui.controls("kodi-video").textContent, "—")
  assert.match(ui.controls("status").textContent, /Capture stopped.*Last measured: 1920 × 1018/)
})

test("Start requests tab audio before it creates a streaming session", async () => {
  const ui = page({ includeAudio: false })
  await wait()
  await ui.controls("start").click()
  assert.match(ui.controls("status").textContent, /tab audio/i)
  assert.equal(ui.stoppedTracks, 1)
  assert.equal(ui.requests.filter(request => request.url === "/api/session").length, 0)
})

test("Turning off tab audio still starts a video capture", async () => {
  const ui = page({ includeAudio: false })
  await wait()
  ui.controls("send-audio").checked = false
  await ui.controls("start").click()
  assert.equal(ui.captureOptions[0].audio, false)
  assert.equal(ui.recorderOptions[0].audioBitsPerSecond, undefined)
  assert.deepEqual(ui.recorderStarts, [500])
})

test("Malformed settings cannot enable capture", async () => {
  for (const overrideSettings of [{ hls: {} }, { kodiRanges: [[1]] }, { kodiPort: "9090" }, { httpPort: 0 }]) {
    const ui = page({ overrideSettings })
    await wait()
    assert.equal(ui.controls("start").disabled, true)
    assert.match(ui.controls("status").textContent, /Restart/)
  }
})

test("An invalid server ID releases the picker without recording", async () => {
  const ui = page({ sessionId: "unknown" })
  await wait()
  await ui.controls("start").click()
  assert.equal(ui.recorderStarts.length, 0)
  assert.equal(ui.stoppedTracks, 2)
  assert.equal(ui.controls("status").dataset.tone, "error")
})

test("Invalid readiness or metrics cannot open a stream in Kodi", async () => {
  for (const overrideStatus of [{ ready: "false" }, { latest: { video: { width: "large" } } }, { transfer: [] },
    { latest: { segment: "segment-000002.ts", sampleSeconds: 2, ageSeconds: -1 } }, { targetSeconds: -1 }]) {
    const ui = page({ overrideStatus })
    await wait()
    await ui.controls("start").click()
    await ui.tick()
    assert.equal(ui.requests.filter(req => req.url.endsWith("/play")).length, 0)
    assert.equal(ui.stoppedTracks, 2)
  }
})

test("Invalid playback values leave playback unconfirmed", async () => {
  const ui = page({ firstPlayStatus: 200, readPlayback: async () => ({ speed: "0" }) })
  await wait()
  await ui.controls("start").click()
  await ui.tick()
  await wait()
  assert.match(ui.controls("status").textContent, /unconfirmed/)
})

test("Invalid display scale or refresh rate cannot open a window", async () => {
  const badScale = page({ displayScale: -1 })
  const badRate = page({ preferences: { source: "new", "match-kodi-display": true },
    readDisplay: async () => ({ width: 1920, height: 1080, fps: 0 }) })
  await wait()
  await chooseWindow(badScale)
  assert.equal(badScale.openRequests.length, 0)
  assert.equal(badRate.controls("open-window").disabled, true)
  assert.equal(badRate.controls("retry-kodi-display").hidden, false)
})

test("An older running server shows the restart action", async () => {
  const ui = page({ legacyServer: true })
  await wait()
  assert.match(ui.controls("status").textContent, /Restart the local server/)
  assert.equal(ui.controls("status").dataset.tone, "error")
  assert.equal(ui.controls("start").disabled, true)
})

async function chooseWindow(ui: ReturnType<typeof page>, { width = 1920, height = 1080, url = "https://example.com/watch" } = {}) {
  ui.controls("source-new").checked = true
  await ui.controls("source-new").fire("change")
  assert.equal(ui.controls("start").disabled, true)
  ui.controls("window-url").value = url
  ui.controls("max-width").value = String(width)
  ui.controls("max-height").value = String(height)
  await ui.controls("open-window").click()
}

test("New Window opens without a URL and can navigate in the popup", async () => {
  const ui = page()
  await wait()
  await chooseWindow(ui, { url: "" })
  assert.equal(ui.openRequests[0]?.url, "about:blank")
  assert.deepEqual(ui.navigations, [])
  assert.equal(ui.controls("start").disabled, false)
  ui.popupAddress.value = "example.test/watch"
  await ui.submitPopup()
  assert.deepEqual(ui.navigations, ["https://example.test/watch"])
})

test("A URL without a scheme is saved and opened over HTTPS", async () => {
  const preferences: Record<string, unknown> = {}
  const ui = page({ preferences })
  await wait()
  const address = "  example.test:8443/watch  "
  ui.controls("window-url").value = address
  await ui.controls("window-url").fire("input")
  await ui.controls("window-url").fire("change")
  await chooseWindow(ui, { url: address })
  assert.equal(preferences["window-url"], "https://example.test:8443/watch")
  assert.deepEqual(ui.navigations, ["https://example.test:8443/watch"])
})

test("New Window rejects unsupported schemes", async () => {
  const ui = page()
  await wait()
  await chooseWindow(ui, { url: "ftp://example.test" })
  assert.match(ui.controls("status").textContent, /HTTP or HTTPS/)
  assert.deepEqual(ui.openRequests, [])
})

test("New Window uses Capture settings on a 1× screen", async () => {
  const ui = page()
  await wait()
  await chooseWindow(ui, { width: 1366, height: 768 })
  assert.equal(ui.controls("window-fields").hidden, false)
  assert.equal(ui.controls("max-width").disabled, false)
  assert.equal(ui.controls("max-height").disabled, false)
  assert.deepEqual(ui.openRequests, [{ url: "about:blank", target: "_blank", features: "popup,width=1366,height=825" }])
  assert.deepEqual(ui.navigations, ["https://example.com/watch"])
  assert.equal(ui.captureOptions.length, 0)
  assert.equal(ui.controls("start").disabled, false)
  ui.setFrameSize(1366, 768)
  await ui.controls("start").click()
  assert.equal("width" in ui.captureOptions[0].video, false)
  assert.equal("height" in ui.captureOptions[0].video, false)
  assert.equal(ui.recorderStarts.length, 1)
  assert.equal(ui.requests.some(request => request.url === "/api/kodi-display"), false)
})

test("Kodi matching blocks Open Window until the destination reports its mode", async () => {
  let reportDisplay!: (mode: DisplayMode) => void
  const pendingMode = new Promise<DisplayMode>(resolve => { reportDisplay = resolve })
  const preferences: Record<string, unknown> = { source: "new" }
  const ui = page({ preferences, displayScale: 2, readDisplay: () => pendingMode })
  await wait()
  ui.controls("match-kodi-display").checked = true
  await ui.controls("match-kodi-display").fire("input")
  const lookups = () => ui.requests.filter(request => request.url === "/api/kodi-display")
  assert.equal(preferences["match-kodi-display"], true)
  assert.equal(lookups().length, 1)
  assert.equal(ui.controls("open-window").disabled, true)
  await ui.controls("open-window").click()
  assert.equal(ui.openRequests.length, 0)

  reportDisplay({ width: 1600, height: 900, fps: 59.94006 })
  await wait()
  assert.equal(ui.controls("open-window").disabled, false)
  assert.match(ui.controls("kodi-display-mode").textContent, /1600 × 900.*59\.94 Hz/)
  await ui.controls("open-window").click()
  assert.equal(ui.openRequests[0]?.features, "popup,width=800,height=507")
  ui.setFrameSize(1600, 900)
  await ui.controls("start").click()
  assert.equal(ui.captureOptions[0]?.video.frameRate.ideal, 59.94006)
  assert.equal(ui.captureOptions[0]?.video.frameRate.max, 59.94006)
  assert.equal(lookups().length, 1)
})

test("A failed Kodi lookup keeps Open Window disabled until a successful retry", async () => {
  let available = false
  const ui = page({ preferences: { source: "new", "match-kodi-display": true },
    readDisplay: async () => available ? { width: 1920, height: 1080, fps: 59.94006 } : null,
  })
  await wait()
  assert.match(ui.controls("kodi-display-mode").textContent, /Kodi did not answer/)
  assert.equal(ui.controls("open-window").disabled, true)
  assert.equal(ui.controls("retry-kodi-display").hidden, false)
  available = true
  await ui.controls("retry-kodi-display").click()
  await wait()
  assert.equal(ui.controls("retry-kodi-display").hidden, true)
  assert.equal(ui.controls("open-window").disabled, false)
})

test("Editing Kodi invalidates an opened window and requeries only when the edit is committed", async () => {
  const destinations: number[] = []
  const ui = page({ preferences: { source: "new", "match-kodi-display": true },
    readDisplay: async ({ kodiPort }) => {
      destinations.push(kodiPort)
      return { width: 1920, height: 1080, fps: 60 }
    },
  })
  await wait()
  await ui.controls("open-window").click()
  assert.equal(ui.controls("start").disabled, false)
  ui.controls("kodi-port").value = "9190"
  await ui.controls("kodi-port").fire("input")
  assert.equal(ui.controls("open-window").disabled, true)
  assert.equal(ui.controls("start").disabled, true)
  assert.deepEqual(destinations, [9090])
  await ui.controls("kodi-port").fire("change")
  await wait()
  assert.deepEqual(destinations, [9090, 9190])
  assert.equal(ui.controls("open-window").disabled, false)
  assert.equal(ui.controls("start").disabled, true)
})

test("A late Kodi response cannot replace the display mode of the new destination", async () => {
  let finishOldLookup!: (mode: DisplayMode) => void
  const oldMode = new Promise<DisplayMode>(resolve => { finishOldLookup = resolve })
  const ui = page({ preferences: { source: "new", "match-kodi-display": true },
    readDisplay: async ({ kodiPort }) => kodiPort === 9090 ? oldMode : { width: 1280, height: 720, fps: 50 },
  })
  await wait()
  ui.controls("kodi-port").value = "9190"
  await ui.controls("kodi-port").fire("input")
  await ui.controls("kodi-port").fire("change")
  await wait()
  finishOldLookup({ width: 1920, height: 1080, fps: 59.94006 })
  await wait()
  assert.match(ui.controls("kodi-display-mode").textContent, /1280 × 720.*50 Hz/)
  await ui.controls("open-window").click()
  assert.equal(ui.openRequests[0]?.features, "popup,width=1280,height=777")
})

test("Open Window keeps the clicked URL while refreshing the display", async () => {
  let answer!: (mode: DisplayMode) => void
  const delayed = new Promise<DisplayMode>(resolve => { answer = resolve })
  const mode = { width: 1280, height: 720, fps: 50 }
  let requests = 0
  const ui = page({
    preferences: { source: "new", "match-kodi-display": true, "window-url": "https://example.test/first" },
    readDisplay: async () => ++requests === 1 ? mode : delayed,
  })
  await wait()
  ui.advanceTime(11000)
  const opening = ui.controls("open-window").click()
  await wait()
  const locked = ui.controls("source-settings").disabled
  ui.controls("window-url").value = "unfinished"
  answer(mode)
  await opening
  assert.deepEqual(ui.navigations, ["https://example.test/first"])
  assert.equal(locked, true)
  assert.equal(ui.controls("source-settings").disabled, false)
})

test("A second Open Window waits for the current Kodi mode", async () => {
  let answerNextLookup!: (mode: DisplayMode) => void
  const secondMode = new Promise<DisplayMode>(resolve => { answerNextLookup = resolve })
  let lookups = 0
  const ui = page({ preferences: { source: "new", "match-kodi-display": true },
    readDisplay: async () => ++lookups === 1 ? { width: 1920, height: 1080, fps: 60 } : secondMode,
  })
  await wait()
  await ui.controls("open-window").click()
  ui.controls("window-url").value = "https://example.test/another-tab"
  await ui.controls("window-url").fire("input")
  const reopen = ui.controls("open-window").click()
  await wait()
  assert.equal(lookups, 2)
  assert.equal(ui.controls("open-window").disabled, true)
  assert.equal(ui.openRequests.length, 1)
  answerNextLookup({ width: 1280, height: 720, fps: 50 })
  await reopen
  assert.equal(ui.openRequests[1]?.features, "popup,width=1280,height=777")
})

for (const age of [9999, 10000]) {
  test("First Open Window checks the Kodi display age at " + age + " ms", async () => {
    const ui = page({ preferences: { source: "new", "match-kodi-display": true } })
    await wait()
    ui.advanceTime(age)
    await ui.controls("open-window").click()
    assert.equal(ui.requests.filter(req => req.url === "/api/kodi-display").length, age === 10000 ? 2 : 1)
    assert.equal(ui.openRequests.length, 1)
  })
}

test("The first Open Window refreshes an older Kodi mode before sizing the popup", async () => {
  let mode = { width: 1920, height: 1080, fps: 60 }
  const ui = page({ preferences: { source: "new", "match-kodi-display": true },
    readDisplay: async () => mode,
  })
  await wait()
  mode = { width: 1280, height: 720, fps: 50 }
  ui.advanceTime(60_000)

  await ui.controls("open-window").click()
  assert.equal(ui.openRequests[0]?.features, "popup,width=1280,height=777")
})

test("A Kodi refresh that outlasts Chrome's click makes the mode ready for a fresh click", async () => {
  let answerNextLookup!: (mode: DisplayMode) => void
  const secondMode = new Promise<DisplayMode>(resolve => { answerNextLookup = resolve })
  let lookups = 0
  const ui = page({ preferences: { source: "new", "match-kodi-display": true },
    readDisplay: async () => ++lookups === 1 ? { width: 1920, height: 1080, fps: 60 } : secondMode,
  })
  await wait()
  await ui.controls("open-window").click()
  const reopen = ui.controls("open-window").click()
  await wait()
  ui.setUserActivation(false)
  answerNextLookup({ width: 1280, height: 720, fps: 50 })
  await reopen
  assert.equal(ui.openRequests.length, 1)
  assert.equal(ui.controls("open-window").disabled, false)
  ui.setUserActivation(true)
  await ui.controls("open-window").click()
  assert.equal(lookups, 2)
  assert.equal(ui.openRequests[1]?.features, "popup,width=1280,height=777")
})

test("New Window detects dimensions that cannot be represented on a 2× screen", async () => {
  for (const [width, height] of [[1365, 768], [1366, 767]]) {
    const ui = page({ displayScale: 2, supportsAvc3: true })
    await wait()
    await chooseWindow(ui, { width, height })
    assert.equal(ui.openRequests.length, 0)
    assert.equal(ui.controls("start").disabled, true)
    assert.match(ui.controls("status").textContent, /1366 × 768/)
    await chooseWindow(ui, { width: 1366, height: 768 })
    assert.equal(ui.openRequests.length, 1)
    assert.equal(ui.controls("start").disabled, false)
  }
})

test("New Window makes room for Chrome's sharing bar on a 2× screen", async () => {
  const ui = page({ devicePixelRatio: 2, displayScale: 2 })
  await wait()
  await chooseWindow(ui)
  assert.equal(ui.openRequests[0]?.features, "popup,width=960,height=597")
  ui.setFrameSize(1920, 1080)
  await ui.controls("start").click()
  assert.equal(ui.recorderStarts.length, 1)
})

test("New Window uses the display scale even when Tab to Kodi is zoomed", async () => {
  for (const displayScale of [1, 2]) {
    const ui = page({ displayScale, devicePixelRatio: displayScale * 1.5 })
    await wait()
    await chooseWindow(ui)
    assert.equal(ui.openRequests[0]?.features, `popup,width=${1920 / displayScale},height=${1080 / displayScale + 57}`)
    const request = ui.requests.find(request => request.url === "/api/display-scale")
    assert.equal(request?.options.method, "POST")
    assert.deepEqual(JSON.parse(String(request?.options.body)), { x: -1599, y: 25 })
  }
})

test("Changing capture dimensions requires reopening the window", async () => {
  const ui = page()
  await wait()
  await chooseWindow(ui)
  assert.equal(ui.controls("start").disabled, false)
  ui.controls("max-width").value = "1600"
  await ui.controls("max-width").fire("input")
  assert.equal(ui.controls("start").disabled, true)
  await ui.controls("start").click()
  assert.equal(ui.captureOptions.length, 0)
  await ui.controls("open-window").click()
  assert.equal(ui.controls("start").disabled, false)
})

test("New Window checks the capture dimensions before opening", async () => {
  const ui = page()
  await wait()
  ui.controls("max-width").setCustomValidity("Invalid width")
  await chooseWindow(ui, { width: 100 })
  assert.deepEqual(ui.openRequests, [])
  assert.equal(ui.controls("start").disabled, true)
})

test("New Window rejects a mismatched frame before creating a stream", async () => {
  const ui = page()
  await wait()
  await chooseWindow(ui)
  const start = ui.controls("start").click()
  await wait()
  ui.expireFrameWait()
  await start
  assert.match(ui.controls("status").textContent, /1920 × 1080.*1920 × 1018/)
  assert.equal(ui.stoppedTracks, 2)
  assert.equal(ui.recorderOptions.length, 0)
  assert.equal(ui.requests.filter(request => request.url === "/api/session").length, 0)
})

test("New Window ignores the provisional screen size until a matching frame arrives", async () => {
  const ui = page({ deliversVideo: false })
  await wait()
  await chooseWindow(ui)
  ui.setFrameSize(3200, 1800)
  const start = ui.controls("start").click()
  await wait()
  ui.deliverFrame(1920, 966)
  await wait()
  assert.equal(ui.recorderStarts.length, 0)
  ui.setFrameSize(1920, 1080)
  ui.deliverFrame(1920, 1080)
  await start
  assert.equal(ui.recorderStarts.length, 1)
  assert.equal(ui.previewAttached(), false)
})

test("New Window releases the tracks if sharing ends before a frame arrives", async () => {
  const ui = page({ deliversVideo: false })
  await wait()
  await chooseWindow(ui)
  const start = ui.controls("start").click()
  await wait()
  ui.endSharing()
  await start
  assert.match(ui.controls("status").textContent, /sharing ended/i)
  assert.equal(ui.stoppedTracks, 2)
  assert.equal(ui.previewAttached(), false)
  assert.equal(ui.controls("start").disabled, false)
})

test("New Window releases the capture when Chrome never delivers a frame", async () => {
  const ui = page({ deliversVideo: false })
  await wait()
  await chooseWindow(ui)
  const start = ui.controls("start").click()
  await wait()
  ui.expireFrameWait()
  await start
  assert.match(ui.controls("status").textContent, /no video frame/i)
  assert.equal(ui.stoppedTracks, 2)
  assert.equal(ui.previewAttached(), false)
})

test("New Window on macOS requests the target and checks native source pixels", async () => {
  const ui = page({ userAgent: "Macintosh Chrome/159.0.0.0", devicePixelRatio: 2, displayScale: 2 })
  await wait()
  await chooseWindow(ui)
  ui.setFrameSize(1920, 1080)
  ui.setNativeSize(1920, 1080)
  await ui.controls("start").click()
  assert.equal(ui.captureOptions[0].video.width?.ideal, 1920)
  assert.equal(ui.captureOptions[0].video.height?.ideal, 1080)
  assert.equal(ui.recorderStarts.length, 1)
})

test("New Window requests an unscaled video track when native size reporting is unavailable", async () => {
  const ui = page({ userAgent: "Macintosh Chrome/135.0.0.0" })
  await wait()
  await chooseWindow(ui)
  ui.setFrameSize(1920, 1080)
  await ui.controls("start").click()
  assert.equal(ui.captureOptions[0]?.video.resizeMode, "none")
  assert.equal(ui.recorderStarts.length, 1)
})

test("A large macOS tab is rejected even when Chrome returns a frame of the requested size", async () => {
  const ui = page({ userAgent: "Macintosh Chrome/159.0.0.0", devicePixelRatio: 2, displayScale: 2 })
  await wait()
  await chooseWindow(ui)
  ui.setFrameSize(1920, 1080)
  ui.setNativeSize(2560, 1440)
  const start = ui.controls("start").click()
  await wait()
  ui.expireFrameWait()
  await start
  assert.match(ui.controls("status").textContent, /1920 × 1080.*2560 × 1440/)
  assert.equal(ui.requests.some(request => request.url === "/api/session"), false)
})

test("A change in native tab pixels stops capture even if the frame size is unchanged", async () => {
  const ui = page({ userAgent: "Macintosh Chrome/159.0.0.0", devicePixelRatio: 2, displayScale: 2 })
  await wait()
  await chooseWindow(ui)
  ui.setFrameSize(1920, 1080)
  ui.setNativeSize(1920, 1080)
  await ui.controls("start").click()
  ui.setNativeSize(2880, 1620)
  ui.emit(new Blob(["resized"]))
  await wait()
  assert.match(ui.controls("status").textContent, /1920 × 1080.*2880 × 1620/)
  assert.equal(ui.requests.some(request => request.url.endsWith("/data")), false)
  assert.ok(ui.requests.some(request => request.url.endsWith("/stop")))
})

for (const [width, height] of [[1280, 720], [1920, 1080], [1600, 900]]) {
  test(`New Window keeps recording when ${width} × ${height} loses exactly two rows`, async () => {
    const ui = page({ userAgent: "Macintosh Chrome/159.0.0.0", devicePixelRatio: 2, supportsAvc3: true })
    await wait()
    await chooseWindow(ui, { width, height })
    ui.setFrameSize(width, height)
    ui.setNativeSize(width, height)
    await ui.controls("start").click()

    ui.setNativeSize(width, height - 2)
    ui.setFrameSize(width, height - 2)
    ui.emit(new Blob(["two rows shorter"]))
    await wait()
    assert.equal(ui.requests.filter(request => request.url.endsWith("/data")).length, 1)

    ui.setFrameSize(width, height)
    ui.setNativeSize(width, height)
    ui.emit(new Blob(["original height"]))
    await wait()
    assert.equal(ui.requests.filter(request => request.url.endsWith("/data")).length, 2)
    assert.equal(ui.requests.some(request => request.url.endsWith("/stop")), false)
  })
}

for (const [width, height] of [[1918, 1078], [1920, 1076], [1920, 1079], [1920, 1082]]) {
  test(`New Window still rejects a ${width} × ${height} frame during a 1920 × 1080 capture`, async () => {
    const ui = page({ supportsAvc3: true })
    await wait()
    await chooseWindow(ui)
    ui.setFrameSize(1920, 1080)
    await ui.controls("start").click()

    ui.setFrameSize(width, height)
    ui.emit(new Blob(["wrong dimensions"]))
    await wait()
    assert.equal(ui.requests.some(request => request.url.endsWith("/data")), false)
    assert.match(ui.controls("status").textContent, new RegExp(`Capture stopped.*${width} × ${height}`))
  })
}

test("New Window keeps exact dimensions when recording with AVC1", async () => {
  const ui = page()
  await wait()
  await chooseWindow(ui)
  ui.setFrameSize(1920, 1080)
  await ui.controls("start").click()
  assert.match(ui.recorderOptions[0].mimeType ?? "", /avc1/)

  ui.setFrameSize(1920, 1078)
  ui.emit(new Blob(["two rows shorter"]))
  await wait()
  assert.equal(ui.requests.some(request => request.url.endsWith("/data")), false)
  assert.match(ui.controls("status").textContent, /Capture stopped.*1920 × 1078/)
})

test("New Window starts AVC3 at the Kodi width with two fewer rows", async () => {
  const ui = page({
    userAgent: "Macintosh Chrome/159.0.0.0", devicePixelRatio: 2, supportsAvc3: true,
    preferences: { source: "new", "match-kodi-display": true },
  })
  await wait()
  await ui.controls("open-window").click()
  ui.setFrameSize(1920, 1078)
  ui.setNativeSize(1920, 1078)

  const start = ui.controls("start").click()
  await wait()
  ui.expireFrameWait()
  await start
  assert.equal(ui.recorderStarts.length, 1)
  ui.emit(new Blob(["first chunk"]))
  await wait()
  assert.ok(ui.requests.some(request => request.url.endsWith("/data")))
})

test("New Window requires exact source and frame dimensions at AVC1 startup", async () => {
  const ui = page({ userAgent: "Macintosh Chrome/159.0.0.0", devicePixelRatio: 2 })
  await wait()
  await chooseWindow(ui)
  ui.setFrameSize(1920, 1078)
  ui.setNativeSize(1920, 1078)

  const start = ui.controls("start").click()
  await wait()
  ui.expireFrameWait()
  await start
  assert.match(ui.controls("status").textContent, /1920 × 1080.*1920 × 1078/)
  assert.equal(ui.recorderStarts.length, 0)
})

test("New Window rejects four missing rows at AVC3 startup", async () => {
  const ui = page({ supportsAvc3: true })
  await wait()
  await chooseWindow(ui)
  ui.setFrameSize(1920, 1076)

  const start = ui.controls("start").click()
  await wait()
  ui.expireFrameWait()
  await start
  assert.match(ui.controls("status").textContent, /1920 × 1080.*1920 × 1076/)
  assert.equal(ui.requests.some(request => request.url === "/api/session"), false)
})

test("A two-row loss in the frame does not allow an oversized native tab", async () => {
  const ui = page({ userAgent: "Macintosh Chrome/159.0.0.0", devicePixelRatio: 2, supportsAvc3: true })
  await wait()
  await chooseWindow(ui)
  ui.setFrameSize(1920, 1080)
  ui.setNativeSize(1920, 1080)
  await ui.controls("start").click()

  ui.setFrameSize(1920, 1078)
  ui.setNativeSize(2560, 1440)
  ui.emit(new Blob(["oversized tab"]))
  await wait()
  assert.equal(ui.requests.some(request => request.url.endsWith("/data")), false)
  assert.match(ui.controls("status").textContent, /Capture stopped.*2560 × 1440/)
})

test("New Window validates the size again after the server creates the session", async () => {
  let finishSession!: () => void
  const pendingSession = new Promise<void>(resolve => { finishSession = resolve })
  const ui = page({ createSession: () => pendingSession })
  await wait()
  await chooseWindow(ui)
  ui.setFrameSize(1920, 1080)
  const start = ui.controls("start").click()
  await wait()
  assert.ok(ui.requests.some(request => request.url === "/api/session"))
  ui.setFrameSize(1600, 900)
  finishSession()
  await start
  assert.equal(ui.recorderStarts.length, 0)
  assert.ok(ui.requests.some(request => request.url.endsWith("/stop")))
})

test("New Window starts if AVC3 loses two rows while the session is being created", async () => {
  let finishSession!: () => void
  const pendingSession = new Promise<void>(resolve => { finishSession = resolve })
  const ui = page({ supportsAvc3: true, createSession: () => pendingSession })
  await wait()
  await chooseWindow(ui)
  ui.setFrameSize(1920, 1080)
  const start = ui.controls("start").click()
  await wait()
  assert.ok(ui.requests.some(request => request.url === "/api/session"))
  ui.setFrameSize(1920, 1078)
  finishSession()
  await start
  assert.equal(ui.recorderStarts.length, 1)
  assert.equal(ui.requests.some(request => request.url.endsWith("/stop")), false)
})

test("A temporary native resize stops recording before the next chunk", async () => {
  const ui = page({ userAgent: "Macintosh Chrome/159.0.0.0", devicePixelRatio: 2 })
  await wait()
  await chooseWindow(ui)
  ui.setFrameSize(1920, 1080)
  ui.setNativeSize(1920, 1080)
  await ui.controls("start").click()
  ui.setNativeSize(2880, 1620)
  ui.setNativeSize(1920, 1080)
  ui.emit(new Blob(["resized then restored"]))
  await wait()
  assert.ok(ui.requests.some(request => request.url.endsWith("/stop")))
  assert.equal(ui.requests.some(request => request.url.endsWith("/data")), false)
})

test("Recording prefers AVC3 when Chrome supports both H.264 sample formats", async () => {
  const ui = page({ supportsAvc3: true })
  await wait()
  await ui.controls("start").click()
  assert.equal(ui.recorderOptions[0]?.mimeType, "video/mp4;codecs=avc3,mp4a.40.2")
})

test("New Window stops sending if its dimensions change during capture", async () => {
  const ui = page()
  await wait()
  await chooseWindow(ui)
  ui.setFrameSize(1920, 1080)
  await ui.controls("start").click()
  ui.setFrameSize(1600, 900)
  ui.emit(new Blob(["resized"]))
  await wait()
  assert.match(ui.controls("status").textContent, /1920 × 1080.*1600 × 900/)
  assert.equal(ui.requests.filter(request => request.url.endsWith("/data")).length, 0)
  assert.ok(ui.requests.some(request => request.url.endsWith("/stop")))
})

test("A resize stop identifies the last measurement and clears live capture stats", async () => {
  const ui = page({ userAgent: "Macintosh Chrome/159.0.0.0", devicePixelRatio: 2 })
  await wait()
  await chooseWindow(ui)
  ui.setFrameSize(1920, 1080)
  ui.setNativeSize(1920, 1080)
  await ui.controls("start").click()
  assert.match(ui.controls("captured-video").textContent, /1920 × 1080/)

  ui.setFrameSize(1920, 1076)
  ui.setNativeSize(1920, 1076)
  await wait()
  assert.match(ui.controls("status").textContent, /Capture stopped.*1920 × 1080.*Last measured: 1920 × 1076.*Click Start to measure again/)
  assert.equal(ui.controls("captured-video").textContent, "—")
  assert.equal(ui.controls("captured-audio").textContent, "—")
  assert.equal(ui.controls("local-audio").textContent, "Capture released")

  ui.setFrameSize(1920, 1080)
  ui.setNativeSize(1920, 1080)
  await ui.controls("start").click()
  assert.equal(ui.recorderStarts.length, 2)
  assert.match(ui.controls("captured-video").textContent, /1920 × 1080/)
  assert.doesNotMatch(ui.controls("status").textContent, /1076/)
})

test("A stop request failure preserves the measurement that stopped capture", async () => {
  const ui = page({ stopFailure: "The server could not release the session." })
  await wait()
  await chooseWindow(ui)
  ui.setFrameSize(1920, 1080)
  await ui.controls("start").click()
  ui.setFrameSize(1600, 900)
  ui.emit(new Blob(["resized"]))
  await wait()
  assert.match(ui.controls("status").textContent, /Last measured: 1600 × 900.*server could not release/)
})

test("Capture remembers the latest frame even with no statistics renderer", async () => {
  const ui = page({ renderCaptureStats: false, overrideStatus: { ready: false } })
  await wait()
  await ui.controls("start").click()
  ui.setFrameSize(1280, 720)
  await ui.tick()
  ui.endSharing()
  await wait()
  assert.match(ui.controls("status").textContent, /Last measured: 1280 × 720/)
})

test("Ending Chrome sharing reports the last measured frame after release", async () => {
  const ui = page()
  await wait()
  await chooseWindow(ui)
  ui.setFrameSize(1920, 1080)
  await ui.controls("start").click()

  ui.endSharing()
  await wait()
  assert.match(ui.controls("status").textContent, /Tab sharing ended.*Last measured: 1920 × 1080/)
  assert.equal(ui.controls("captured-video").textContent, "—")
})

test("A blocked New Window cannot start a capture", async () => {
  const ui = page({ popupBlocked: true })
  await wait()
  await chooseWindow(ui)
  assert.match(ui.controls("status").textContent, /pop-up/i)
  assert.equal(ui.controls("start").disabled, true)
  assert.equal(ui.captureOptions.length, 0)
})

test("The full decimal HLS window can be entered as the start buffer", async () => {
  const ui = page({ preferences: { "segment-seconds": 1.4, "playlist-size": 3, "start-buffer": 4.2 } })
  await wait()
  assert.equal(ui.controls("start-buffer").max, "4.2")
  assert.equal(ui.controls("start-buffer").checkValidity(), true)
})

for (const source of ["existing", "new"]) {
  test(source + " capture releases non-tab sources before creating a session", async () => {
    for (const surface of ["window", "monitor", ""]) {
      const ui = page({ surface, includeAudio: false, preferences: { "send-audio": false } })
      await wait()
      if (source === "new") await chooseWindow(ui)
      await ui.controls("start").click()
      assert.equal(ui.stoppedTracks, 1)
      assert.equal(ui.recorderStarts.length, 0)
      assert.equal(ui.requests.some(request => request.url === "/api/session"), false)
      assert.match(ui.controls("status").textContent, /Chrome Tab/)
      assert.equal(ui.captureOptions[0].monitorTypeSurfaces, "exclude")
    }
  })
}

test("A slow automatic open cannot delay detection of a stopped encoder", async () => {
  let release!: () => void
  const playDelay = new Promise<void>(resolve => { release = resolve })
  const overrideStatus = { ready: true, error: null as string | null }
  const ui = page({ firstPlayStatus: 200, playDelay, overrideStatus })
  await wait()
  await ui.controls("start").click()
  const opening = ui.tick()
  await wait()
  try {
    await ui.tick()
    assert.equal(ui.requests.filter(request => request.url.endsWith("/play")).length, 1)
    overrideStatus.ready = false
    overrideStatus.error = "FFmpeg stopped."
    await ui.tick()
    assert.equal(ui.stoppedTracks, 2)
    assert.match(ui.controls("status").textContent, /FFmpeg stopped/)
  } finally {
    release()
    await opening
  }
  await wait()
  assert.equal(ui.requests.some(request => request.url.endsWith("/kodi")), false)
  assert.match(ui.controls("status").textContent, /FFmpeg stopped/)
})

test("Only a temporary buffer refusal retries automatically on a ready poll", async () => {
  for (const [firstPlayStatus, expected] of [[409, 2], [502, 1], [200, 1]]) {
    const ui = page({ firstPlayStatus })
    await wait()
    await ui.controls("start").click()
    await ui.tick()
    await ui.tick()
    await ui.tick()
    assert.equal(ui.requests.filter(request => request.url.endsWith("/play")).length, expected)
  }
})

test("Validate the exact session settings with the server before capture", async () => {
  const ui = page()
  await wait()
  await ui.controls("start").click()
  const check = ui.requests.find(request => request.url === "/api/session/check")
  const create = ui.requests.find(request => request.url === "/api/session")
  assert.ok(check && create)
  assert.equal(check.options.body, create.options.body)
  assert.ok(ui.requests.indexOf(check) < ui.requests.indexOf(create))
})

async function expireDuringCheck(ui: ReturnType<typeof page>) {
  await wait()
  ui.setUserActivation(true)
  const pending = ui.controls("start").click()
  ui.setUserActivation(false)
  await pending
  assert.equal(ui.captureOptions.length, 0)
  assert.match(ui.controls("status").textContent, /Click Start/)
  ui.setUserActivation(true)
}

test("A fresh click uses an expired-activation check synchronously and only once", async () => {
  const ui = page()
  await expireDuringCheck(ui)
  ui.advanceTime(4999)
  const retry = ui.controls("start").click()
  assert.equal(ui.captureOptions.length, 1)
  ui.setUserActivation(false)
  await retry
  assert.equal(ui.recorderStarts.length, 1)
  assert.equal(ui.requests.filter(r => r.url === "/api/session/check").length, 1)
  await ui.controls("stop").click()
  ui.setUserActivation(true)
  await ui.controls("start").click()
  assert.equal(ui.requests.filter(r => r.url === "/api/session/check").length, 2)
})

test("Edits, a changed request, timeout and pagehide invalidate the spare check", async () => {
  for (const event of ["edit", "request", "timeout", "hide", "url"]) {
    const ui = page()
    await expireDuringCheck(ui)
    if (event === "edit") {
      ui.controls("video-mbps").value = "21"
      await ui.controls("video-mbps").fire("input")
      ui.controls("video-mbps").value = "20"
      await ui.controls("video-mbps").fire("input")
    }
    if (event === "request") ui.controls("video-mbps").value = "21"
    if (event === "timeout") ui.advanceTime(5000)
    if (event === "hide") ui.hide()
    if (event === "url") await ui.controls("window-url").fire("input")
    const retry = ui.controls("start").click()
    assert.equal(ui.captureOptions.length, 0, event)
    await retry
    assert.equal(ui.requests.filter(r => r.url === "/api/session/check").length, 2, event)
  }
})

for (const reason of ["field", "recorder"]) {
  test("A failed " + reason + " check consumes the one-use retry", async () => {
    let available = true
    const ui = page({ recorderAvailable: () => available })
    await expireDuringCheck(ui)
    if (reason === "field") ui.controls("max-width").value = ""
    else available = false
    await ui.controls("start").click()
    assert.equal(ui.captureOptions.length, 0)
    available = true
    ui.controls("max-width").value = "1920"
    await ui.controls("start").click()
    assert.equal(ui.requests.filter(r => r.url === "/api/session/check").length, 2, reason)
    assert.equal(ui.recorderStarts.length, 1)
  })
}

test("A session taken after the check releases the tracks on the one-use retry", async () => {
  const ui = page({ createSession: async () => { throw new Error("Busy") } })
  await expireDuringCheck(ui)
  await ui.controls("start").click()
  assert.equal(ui.requests.filter(r => r.url === "/api/session/check").length, 1)
  assert.equal(ui.recorderStarts.length, 0)
  assert.equal(ui.stoppedTracks, 2)
})

test("The capture plan shows the HLS reserve and clears stale estimates after an edit", async () => {
  const ui = page({ preferences: { "playlist-size": 3, "start-buffer": 5 } })
  await wait()
  await ui.controls("start").click()
  const plan = ui.controls("capture-plan")
  assert.match(plan.textContent, /1\.8 s.*4 s.*67\.88 MiB.*96\.57 MiB/)
  assert.equal(plan.hidden, false)
  await ui.controls("stop").click()
  await ui.controls("video-mbps").fire("input")
  assert.equal(plan.hidden, true)
  assert.equal(plan.textContent, "")
})

test("Small queue margins and one-frame overruns have independent nonblocking warnings", async () => {
  for (const [rate, fps, margin, frame] of [[88.8, 60, true, false], [88, 10, false, true],
    [89.4, 60, true, true], [20, 60, false, false]] as const) {
    const ui = page({ preferences: { "send-audio": false, "video-mbps": rate, fps, "keyframe-ms": 3000,
      "segment-seconds": 1.5, "playlist-size": 4 } })
    await wait()
    await ui.controls("start").click()
    assert.equal(ui.recorderStarts.length, 1)
    const plan = ui.controls("capture-plan").textContent
    assert.equal(/queue margin/i.test(plan), margin)
    assert.equal(/one extra frame/i.test(plan), frame)
    if (margin && frame) assert.match(plan, /29,432 B.*33,711,250 B.*2900 ms/s)
  }
})

test("An invalid budget response cannot reach the capture picker", async () => {
  const ui = page({ checkSettings: () => new Response(JSON.stringify({ hls: { targetSeconds: -2 } })) })
  await wait()
  await ui.controls("start").click()
  assert.equal(ui.captureOptions.length, 0)
  assert.match(ui.controls("status").textContent, /Invalid server response/)
})

test("A missing publication clears the segment and its age without losing counters", async () => {
  const overrideStatus: Record<string, unknown> = {}
  const ui = page({ overrideStatus })
  await wait()
  await ui.controls("start").click()
  await ui.tick()
  overrideStatus.latest = null
  overrideStatus.ready = false
  await ui.tick()
  assert.equal(ui.controls("segment").textContent, "—")
  assert.equal(ui.controls("segment-age").textContent, "—")
  assert.match(ui.controls("delivered").textContent, /9\.00 MB/)
  assert.equal(ui.controls("play").disabled, true)
})

test("Reject an unaffordable HLS window before opening the capture picker", async () => {
  const ui = page({ preferences: { "video-mbps": 100, "segment-seconds": 6, "playlist-size": 8 } })
  await wait()
  await ui.controls("start").click()
  assert.equal(ui.captureOptions.length, 0)
  assert.match(ui.controls("status").textContent, /memory/)
  ui.controls("video-mbps").value = "20"
  await ui.controls("start").click()
  assert.equal(ui.recorderStarts.length, 1)
  const request = ui.requests.find(r => r.url === "/api/session")
  assert.equal(JSON.parse(String(request?.options.body)).videoBitsPerSecond, 20_000_000)
})

test("A nominal fragment larger than the queue is rejected before requesting capture", async () => {
  const ui = page({ preferences: {
    "video-mbps": 100, "keyframe-ms": 3000, "segment-seconds": 1.5, "playlist-size": 4,
  } })
  await wait()
  await ui.controls("start").click()
  assert.equal(ui.captureOptions.length, 0)
  assert.match(ui.controls("status").textContent, /queue/)
  ui.controls("keyframe-ms").value = "2000"
  await ui.controls("start").click()
  assert.equal(ui.recorderStarts.length, 1)
})

test("The browser applies the advertised queue capacity even on the first blob", async () => {
  const ui = page({ overrideSettings: { maxQueueBytes: 4 } })
  await wait()
  await ui.controls("start").click()
  ui.emit(new Blob(["12345"]))
  await wait()
  assert.equal(ui.stoppedTracks, 2)
  assert.match(ui.controls("status").textContent, /queue/)
})

test("A large MP4 blob is split into ordered uploads before the next blob", async () => {
  const ui = page({ maxChunkBytes: 4 })
  await wait()
  await ui.controls("start").click()
  ui.emit(new Blob(["abcdefghi"]))
  ui.emit(new Blob(["jklm"]))
  await wait()
  const pieces = ui.requests.filter(req => req.url.endsWith("/data"))
  assert.deepEqual(await Promise.all(pieces.map(req => (req.options.body as Blob).text())), ["abcd", "efgh", "i", "jklm"])
  assert.equal(ui.stoppedTracks, 0)
})

test("An invalid server upload limit cannot start the recorder", async () => {
  const ui = page({ maxChunkBytes: 0 })
  await wait()
  assert.equal(ui.controls("start").disabled, true)
})

test("A Kodi acknowledgement alone does not confirm playback", async () => {
  let playback: { speed: number } | null = null
  const ui = page({ firstPlayStatus: 200, readPlayback: async () => playback })
  await wait()
  await ui.controls("start").click()
  await ui.tick()
  await wait()
  const status = () => ui.controls("status").textContent
  assert.doesNotMatch(status(), /Playing/)
  playback = { speed: 1 }
  await ui.tickKodi()
  assert.match(status(), /Playing/)
  playback = { speed: 0 }
  await ui.tickKodi()
  assert.match(status(), /Paused/)
  playback = null
  await ui.tickKodi()
  assert.doesNotMatch(status(), /Playing|Paused/)
})

test("Page hide during session creation releases tracks and retires a late ID", async () => {
  let finish!: () => void
  const created = new Promise<void>(resolve => { finish = resolve })
  const ui = page({ createSession: () => created })
  await wait()
  const starting = ui.controls("start").click()
  await wait()
  assert.equal(ui.requests.at(-1)?.url, "/api/session")
  ui.hide()
  assert.equal(ui.stoppedTracks, 2)
  finish()
  await starting
  const stops = ui.requests.filter(req => req.url.endsWith("/stop"))
  assert.equal(stops.length, 1)
  assert.equal(stops[0].options.keepalive, true)
  assert.equal(ui.stoppedTracks, 2)
  assert.equal(ui.recorderStarts.length, 0)
  assert.equal(ui.controls("start").disabled, false)
})

test("A late tab selection cannot start recording after page hide", async () => {
  let finish!: () => void
  const selecting = new Promise<void>(resolve => { finish = resolve })
  const ui = page({ chooseTab: () => selecting })
  await wait()
  const starting = ui.controls("start").click()
  await wait()
  assert.equal(ui.captureOptions.length, 1)
  ui.hide()
  finish()
  await starting
  assert.equal(ui.stoppedTracks, 2)
  assert.equal(ui.requests.some(req => req.url === "/api/session"), false)
  assert.equal(ui.recorderStarts.length, 0)
})

test("Page hide detaches a stalled video preview without waiting for a frame", async () => {
  const ui = page({ deliversVideo: false })
  await wait()
  await chooseWindow(ui)
  const starting = ui.controls("start").click()
  await wait()
  assert.equal(ui.previewAttached(), true)
  ui.hide()
  await wait()
  assert.equal(ui.previewAttached(), false)
  await starting
  assert.equal(ui.stoppedTracks, 2)
  assert.equal(ui.requests.some(req => req.url === "/api/session"), false)
})

test("Stopping and restarting capture leaves the source controls independent", async () => {
  const ui = page()
  await wait()
  await ui.controls("start").click()
  assert.equal(ui.controls("source-settings").disabled, true)
  assert.equal(ui.controls("stop").disabled, false)
  await ui.controls("stop").click()
  assert.equal(ui.controls("source-settings").disabled, false)
  assert.equal(ui.controls("start").disabled, false)
  assert.equal(ui.controls("stop").disabled, true)
  await chooseWindow(ui)
  ui.setFrameSize(1920, 1080)
  await ui.controls("start").click()
  assert.equal(ui.recorderStarts.length, 2)
  await ui.controls("stop").click()
  assert.equal(ui.controls("start").disabled, false)
  assert.equal(ui.stoppedTracks, 4)
})

test("A detached player cannot update a later capture", async () => {
  let finish!: (value: { speed: number }) => void
  const pending = new Promise<{ speed: number }>(resolve => { finish = resolve })
  const ui = page({ firstPlayStatus: 200, readPlayback: () => pending })
  await wait()
  await ui.controls("start").click()
  await ui.tick()
  await ui.controls("stop").click()
  await ui.controls("start").click()
  finish({ speed: 1 })
  await wait()
  assert.match(ui.controls("status").textContent, /Building/)
  assert.equal(ui.controls("play").disabled, true)
  assert.equal(ui.controls("kodi-state").textContent, "—")
})

test("An older playback response cannot overwrite a failed replay", async () => {
  let finish!: (value: { speed: number }) => void
  const pending = new Promise<{ speed: number }>(resolve => { finish = resolve })
  const ui = page({ firstPlayStatus: 200, readPlayback: () => pending, retryFailure: true })
  await wait()
  await ui.controls("start").click()
  await ui.tick()
  await ui.controls("play").click()
  finish({ speed: 1 })
  await wait()
  assert.match(ui.controls("status").textContent, /offline/)
})

test("The real form limits reject oversize windows and off-step values", async () => {
  const ui = page()
  await wait()
  await chooseWindow(ui, { width: 2560, height: 1440 })
  assert.equal(ui.openRequests.length, 0)
  for (const [id, value] of [["max-width", "319"], ["fps", "61"], ["chunk-ms", "275"], ["keyframe-ms", "550"],
    ["video-mbps", "20.05"], ["segment-seconds", "1.85"], ["start-buffer", "5.55"], ["kodi-port", ""]]) {
    const field = ui.controls(id)
    field.value = value
    assert.equal(field.checkValidity(), false, id)
    assert.equal(field.reportValidity(), false, id)
  }
  ui.controls("fps").value = "59.94006"
  assert.equal(ui.controls("fps").reportValidity(), true)
})

test("A missing numeric rule keeps the control page disabled", async () => {
  const ui = page({ overrideSettings: { numberRules: {} } })
  await wait()
  assert.equal(ui.controls("start").disabled, true)
  assert.match(ui.controls("status").textContent, /Restart/)
})

test("Closing an upload queue discards remaining slices and later blobs", async () => {
  let release!: () => void
  const first = new Promise<void>(resolve => { release = resolve })
  const ui = page({ maxChunkBytes: 2, upload: () => first })
  await wait()
  await ui.controls("start").click()
  ui.emit(new Blob(["abcd"]))
  ui.emit(new Blob(["ef"]))
  await wait()
  const request = ui.requests.find(r => r.url.endsWith("/data"))
  assert.equal(request?.options.signal?.aborted, false)
  await ui.controls("stop").click()
  assert.equal(request?.options.signal?.aborted, true)
  assert.equal(ui.requests.find(r => r.url.endsWith("/stop"))?.options.signal?.aborted, false)
  release()
  await wait()
  assert.equal(ui.requests.filter(r => r.url.endsWith("/data")).length, 1)
  assert.equal(ui.stoppedTracks, 2)
})

test("The preflight accounts for capture FPS before choosing a tab", async () => {
  const ui = page({ preferences: {
    "fps": 24, "video-mbps": 86, "send-audio": false, "segment-seconds": 1.3, "keyframe-ms": 1300, "playlist-size": 20,
  } })
  await wait()
  await ui.controls("start").click()
  assert.match(ui.controls("status").textContent, /memory/)
  assert.equal(ui.captureOptions.length, 0)
})

test("The memory check covers HLS cuts on the next keyframe", async () => {
  const ui = page({ preferences: {
    "video-mbps": 92, "keyframe-ms": 3000, "segment-seconds": 3.5, "playlist-size": 7,
  } })
  await wait()
  await ui.controls("start").click()
  assert.equal(ui.captureOptions.length, 0)
  assert.match(ui.controls("status").textContent, /memory/)
  ui.controls("video-mbps").value = "70"
  await ui.controls("start").click()
  assert.equal(ui.recorderStarts.length, 1)
})

test("Replay failure clears speed, position and decoders from the prior playback", async () => {
  const ui = page({ firstPlayStatus: 200, retryFailure: true, readPlayback: async () => ({
    speed: 1, time: { seconds: 17 }, videoDecoder: "h264", audioDecoder: "aac",
  }) })
  await wait()
  await ui.controls("start").click()
  await ui.tick()
  await wait()
  assert.match(ui.controls("kodi-position").textContent, /00:00:17/)
  await ui.controls("play").click()
  assert.match(ui.controls("status").textContent, /offline/)
  for (const id of ["kodi-state", "kodi-position", "kodi-video", "kodi-audio"]) {
    assert.equal(ui.controls(id).textContent, "—")
  }
})

test("Missing playback speed never renders a speed multiplier", async () => {
  const ui = page({ firstPlayStatus: 200, readPlayback: async () => ({ speed: null }) })
  await wait()
  await ui.controls("start").click()
  await ui.tick()
  await wait()
  assert.match(ui.controls("status").textContent, /unconfirmed/)
  assert.doesNotMatch(ui.controls("kodi-state").textContent, /Speed|×/)
})

test("Queued bytes across multiple blobs include the in-flight slices", async () => {
  let release!: () => void
  const blocked = new Promise<void>(resolve => { release = resolve })
  const ui = page({ upload: () => blocked })
  await wait()
  await ui.controls("start").click()
  const mib = new Blob([new Uint8Array(1024 * 1024)])
  ui.emit(new Blob(Array<Blob>(32).fill(mib)))
  await wait()
  const uploads = () => ui.requests.filter(req => req.url.endsWith("/data"))
  assert.equal(uploads().length, 1)
  assert.equal((uploads()[0].options.body as Blob).size, 24 * 1024 * 1024)
  assert.equal(ui.stoppedTracks, 0)
  ui.emit(new Blob(["x"]))
  await wait()
  release()
  await wait()
  assert.match(ui.controls("status").textContent, /queue filled/)
  assert.equal(ui.stoppedTracks, 2)
  assert.equal(uploads().length, 1)
})
