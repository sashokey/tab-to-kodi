function enableControls() {
  const useNewWindow = controls["source-new"].checked
  const busy = SourceWindow.isOpening() || Capture.busy()
  controls.start.disabled = !settings || busy || (useNewWindow && !SourceWindow.matchingWindow())
  controls.stop.disabled = !Capture.canStop()
  controls.play.disabled = !Capture.canPlay()
  controls["capture-settings"].disabled = !settings || busy
  controls["advanced-settings"].disabled = !settings || busy
  controls["source-settings"].disabled = !settings || busy
  controls["window-fields"].hidden = !useNewWindow
  controls["open-window"].disabled = !settings || busy || !SourceWindow.requestedWindow()
  controls["mute-local"].disabled = !controls["send-audio"].checked
  controls["audio-kbps"].disabled = !controls["send-audio"].checked
  const segmentMicros = Math.round(number("segment-seconds") * 1_000_000)
  controls["start-buffer"].max = String(number("playlist-size") * segmentMicros / 1_000_000)
  SourceWindow.renderDisplayControls()
}

function settingsChanged() {
  const options = currentOptions()
  showStat("destination", options.server.kodiHost + ":" + options.server.kodiPort)
  showStat("target", unit(options.recorder.videoBitsPerSecond / 1_000_000, "Mbps"))
  enableControls()
}

async function initialize() {
  try {
    const config = await Server.readJson<ServerSettings>("/api/settings")
    Preferences.checkConfig(config)
    settings = config
    Preferences.restoreSettings(config)
    settingsChanged()
    show("Ready to share.")
    void SourceWindow.loadKodiDisplay()
  } catch (error) {
    show(errorMessage(error), "error")
  } finally {
    enableControls()
  }
}

for (const id of FIELD_IDS) {
  controls[id].addEventListener("input", () => {
    if (id === "match-kodi-display") {
      SourceWindow.sourceChanged()
      void SourceWindow.loadKodiDisplay()
    }
    settingsChanged()
    Preferences.saveCapturePreference(id)
  })
}
for (const id of ["source-existing", "source-new"] as const) {
  controls[id].addEventListener("change", () => {
    SourceWindow.sourceChanged()
    void SourceWindow.loadKodiDisplay()
    void Preferences.savePreferences({ source: controls["source-new"].checked ? "new" : "existing" })
  })
}
for (const id of ["kodi-host", "kodi-port"] as const) {
  controls[id].addEventListener("change", SourceWindow.loadKodiDisplay)
}
controls["retry-kodi-display"].addEventListener("click", SourceWindow.retryLookup)
controls["window-url"].addEventListener("input", () => {
  SourceWindow.sourceChanged()
  Preferences.scheduleSourceAddress()
})
controls["window-url"].addEventListener("change", Preferences.flushSourceAddress)
controls["open-window"].addEventListener("click", () => {
  if (!Capture.busy()) return SourceWindow.openSourceWindow()
})
controls.start.addEventListener("click", Capture.startCapture)
controls.stop.addEventListener("click", () => Capture.stopCapture())
controls.play.addEventListener("click", Capture.play)
addEventListener("pagehide", () => {
  Preferences.flushSourceAddress()
  void Capture.stopCapture("Capture ended.", "normal", true)
})
initialize()
