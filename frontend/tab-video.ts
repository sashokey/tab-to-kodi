namespace TabVideo {
  type DisplayTrackSettings = MediaTrackSettings & { screenPixelRatio?: number }

  const AVC3_MIME_TYPE = "video/mp4;codecs=avc3,mp4a.40.2"
  const MIME_TYPES = [AVC3_MIME_TYPE, "video/mp4;codecs=avc1,mp4a.40.2"]

  const CHROME_NATIVE_CAPTURE_SIZE_VERSION = 136
  const CAPTURE_HEIGHT_STEP_PIXELS = 2

  const WINDOW_FRAME_TIMEOUT_MS = 3000
  const CHOOSE_NEW_TAB = "Choose the new tab under Chrome Tab."

  export function sameFrameSize(actual: Partial<FrameSize> | undefined, expected: FrameSize): boolean {
    return actual?.width === expected.width && actual.height === expected.height
  }

  export function allowedWindowFrameSizes(expected: FrameSize, mimeType: string): WindowFrameSizes {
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

  export function reportsNativeTabSize(): boolean {
    const chrome = /\bMacintosh\b.*\bChrome\/(\d+)/.exec(navigator.userAgent)
    return Number(chrome?.[1]) >= CHROME_NATIVE_CAPTURE_SIZE_VERSION
  }

  export function windowCaptureError(track: MediaStreamTrack | undefined, sizes: WindowFrameSizes,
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

  async function waitForWindowFrame(track: MediaStreamTrack, sizes: WindowFrameSizes, signal: AbortSignal) {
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
        signal.addEventListener("abort", () => reject(signal.reason), options)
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
  export function recorderFormat(): string {
    const mimeType = typeof MediaRecorder !== "undefined" &&
      MIME_TYPES.find(type => MediaRecorder.isTypeSupported(type))
    if (!mimeType || !navigator.mediaDevices?.getDisplayMedia) {
      throw new Error("Open this page in Chrome with H.264 and AAC recording support.")
    }
    return mimeType
  }

  export async function verify(captured: MediaStream, options: StreamOptions, signal: AbortSignal, sizes?: WindowFrameSizes) {
    const videoTrack = captured.getVideoTracks()[0]
    if (!videoTrack) throw new Error("Chrome did not provide a video track.")
    if (videoTrack.getSettings().displaySurface !== "browser") {
      throw new Error(sizes ? CHOOSE_NEW_TAB : "Choose a tab under Chrome Tab.")
    }
    if (sizes) {
      show("Waiting for the Chrome tab video…")
      await waitForWindowFrame(videoTrack, sizes, signal)
    }
    if (options.capture.audio && !captured.getAudioTracks().length) {
      throw new Error("Start again and enable tab audio in the sharing dialog.")
    }
    return videoTrack
  }
}
