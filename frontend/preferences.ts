namespace Preferences {
  type PreferenceId = FieldId | "source" | "window-url"
  type PreferenceEdits = Partial<Record<PreferenceId, string | number | boolean>>

  const preferenceEditor = crypto.randomUUID()
  const latestPreferenceEdit = new Map<string, number>()
  const failedPreferenceEdits = new Set<string>()
  let preferenceRevision = 0
  let unsavedStartBuffer = false
  let addressTimer: number | undefined
  const ADDRESS_SAVE_DELAY_MS = 300

  export async function savePreferences(preferences: PreferenceEdits) {
    if (!settings) return
    const revision = ++preferenceRevision
    const ids = Object.keys(preferences)
    for (const id of ids) latestPreferenceEdit.set(id, revision)
    const body = JSON.stringify({ editor: preferenceEditor, revision, preferences })
    const saved = await Server.request("/api/settings", "POST", body, { keepalive: true }).then(() => true, () => false)
    for (const id of ids) {
      if (latestPreferenceEdit.get(id) !== revision) continue
      if (saved) failedPreferenceEdits.delete(id)
      else failedPreferenceEdits.add(id)
    }
    const feedback = controls["settings-error"]
    feedback.textContent = "Could not save settings."
    feedback.hidden = failedPreferenceEdits.size === 0
  }

  export function saveCapturePreference(id: FieldId) {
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

  export function scheduleSourceAddress() {
    clearTimeout(addressTimer)
    addressTimer = setTimeout(flushSourceAddress, ADDRESS_SAVE_DELAY_MS)
  }

  export function flushSourceAddress() {
    if (addressTimer === undefined) return
    clearTimeout(addressTimer)
    addressTimer = undefined
    const input = controls["window-url"].value.trim()
    try {
      void savePreferences({ "window-url": input ? SourceAddress.parse(input).href : "" })
    } catch {
      return
    }
  }

  export function restoreSettings(config: ServerSettings) {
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

  export function checkConfig(config: ServerSettings) {
    const validRules = FIELD_IDS.every(id => {
      if (controls[id].type !== "number") return true
      const rule = config.numberRules?.[id]
      return rule && Number.isFinite(rule.min) && Number.isFinite(rule.max) && rule.min <= rule.max &&
        (rule.step === "any" || (Number.isFinite(rule.step) && rule.step > 0))
    })
    if (!config.hls || !validRules || !Array.isArray(config.kodiRanges) ||
        !Number.isSafeInteger(config.maxChunkBytes) || config.maxChunkBytes <= 0 ||
        !Number.isSafeInteger(config.maxQueueBytes) || config.maxQueueBytes <= 0) {
      throw new Error("Restart the local server and reload this page to use the new dashboard.")
    }
  }
}
