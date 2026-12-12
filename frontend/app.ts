function connect(config: ServerSettings) {
  const source = createSourceWindow({
    changed: enableControls,
    show,
    selection: () => sourceSelection(config),
    address: () => controls["window-url"].value.trim(),
    validateSize: () => validateFields(CAPTURE_SIZE_FIELDS),
  })
  const capture = createCapture({
    ...Dashboard,
    changed: enableControls,
    show,
    openSettings: () => controls["playlist-size"].closest("details")?.setAttribute("open", ""),
  }, config)

  function enableControls() {
    const useNewWindow = controls["source-new"].checked
    const busy = source.isOpening() || capture.busy()
    controls.start.disabled = busy || (useNewWindow && !source.matchingWindow())
    controls.stop.disabled = !capture.canStop()
    controls.play.disabled = !capture.canPlay()
    controls["capture-settings"].disabled = busy
    controls["advanced-settings"].disabled = busy
    controls["source-settings"].disabled = busy
    controls["window-fields"].hidden = !useNewWindow
    controls["open-window"].disabled = busy || !source.requestedWindow()
    controls["mute-local"].disabled = !controls["send-audio"].checked
    controls["audio-kbps"].disabled = !controls["send-audio"].checked
    const segmentMicros = Math.round(number("segment-seconds") * 1_000_000)
    controls["start-buffer"].max = String(number("playlist-size") * segmentMicros / 1_000_000)
    renderDisplayControls(sourceSelection(config), source.currentDisplay())
  }

  function settingsChanged() {
    capture.invalidateCheck()
    showStat("destination", destinationKey(kodiDestination()))
    showStat("target", unit(number("video-mbps"), "Mbps"))
    enableControls()
  }

  function start() {
    if (capture.busy() || source.isOpening()) return
    const useNewWindow = controls["source-new"].checked
    const captureWindow = useNewWindow ? source.matchingWindow() : undefined
    if (useNewWindow && !captureWindow) return capture.invalidateCheck()
    if (!validateFields(FIELD_IDS)) return capture.invalidateCheck()
    const options = currentOptions(captureWindow)
    if (!validKodiHost(options.server.kodiHost, config)) {
      capture.invalidateCheck()
      show("Enter a local IPv4 address for Kodi.", "error")
      controls["kodi-host"].closest("details")?.setAttribute("open", "")
      controls["kodi-host"].focus()
      return
    }
    return capture.startCapture(options, captureWindow)
  }

  for (const id of FIELD_IDS) {
    controls[id].addEventListener("input", () => {
      if (id === "match-kodi-display") {
        source.sourceChanged()
        void source.loadKodiDisplay()
      }
      settingsChanged()
      Preferences.saveCapturePreference(id, config)
    })
  }
  for (const id of ["source-existing", "source-new"] as const) {
    controls[id].addEventListener("change", () => {
      capture.invalidateCheck()
      source.sourceChanged()
      void source.loadKodiDisplay()
      void Preferences.savePreferences({ source: controls["source-new"].checked ? "new" : "existing" })
    })
  }
  for (const id of ["kodi-host", "kodi-port"] as const) {
    controls[id].addEventListener("change", source.loadKodiDisplay)
  }
  controls["retry-kodi-display"].addEventListener("click", source.retryLookup)
  controls["window-url"].addEventListener("input", () => {
    capture.invalidateCheck()
    source.sourceChanged()
    Preferences.scheduleSourceAddress()
  })
  controls["window-url"].addEventListener("change", Preferences.flushSourceAddress)
  controls["open-window"].addEventListener("click", () => {
    if (capture.busy()) return
    capture.invalidateCheck()
    return source.openSourceWindow()
  })
  controls.start.addEventListener("click", start)
  controls.stop.addEventListener("click", () => capture.stopCapture())
  controls.play.addEventListener("click", capture.play)
  addEventListener("pagehide", () => {
    capture.invalidateCheck()
    Preferences.flushSourceAddress()
    void capture.stopCapture("Capture ended.", "normal", true)
  })

  settingsChanged()
  show("Ready to share.")
  void source.loadKodiDisplay()
}

async function initialize() {
  controls.start.disabled = true
  try {
    const config = await Server.readJson("/api/settings", Responses.settings)
    Preferences.restoreSettings(config)
    connect(config)
  } catch (error) {
    show(errorMessage(error), "error")
  }
}

initialize()
