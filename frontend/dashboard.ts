namespace Dashboard {
  const pair = (first: Stat, second: Stat) => first != null && second != null ? first + " / " + second : undefined

  const join = (...values: (Stat | false)[]) => values.filter(value => value != null && value !== "" && value !== false && value !== "—").join(" · ") || undefined
  const mb = (bytes?: number | null) => bytes == null ? undefined : (bytes / 1_000_000).toFixed(2) + " MB"

  const mib = (bytes: number) => (bytes / 1048576).toFixed(2) + " MiB"

  export function showPlan(plan?: CapturePlan) {
    const hint = controls["capture-plan"]
    hint.hidden = !plan
    hint.textContent = ""
    if (!plan) return
    const { hls } = plan
    const lines = [
      join("HLS " + hls.requestedSeconds + " s requested", hls.targetSeconds + " s initial target",
        mib(hls.nominalBytes) + " nominal", mib(hls.maximumBytes) + " with reserve"),
    ]
    if (plan.queueWarning) lines.push("Queue margin is only " + plan.freeBytes.toLocaleString("en-US") + " B.")
    if (plan.frameRisk) {
      lines.push("One extra frame could increase the fragment from " + plan.fragmentBytes.toLocaleString("en-US") +
        " B to " + plan.lateFrameBytes.toLocaleString("en-US") + " B and overflow the queue.")
    }
    if (plan.suggestedKeyframeMs) lines.push("Try a keyframe interval of " + plan.suggestedKeyframeMs + " ms.")
    hint.textContent = lines.join("\n")
  }

  export function reset() {
    for (const id of STAT_IDS) showStat(id)
  }

  export function uploadFailure(count: number) {
    showStat("upload-errors", count + " in browser")
  }

  export function updateCaptureStats(stats: CaptureStats) {
    const { video, audio } = stats
    showStat("captured-video", join(resolution(video), video?.frameRate ? unit(video.frameRate, "FPS") : undefined, video?.displaySurface))
    showStat("captured-audio", join(audio?.sampleRate && unit(audio.sampleRate, "Hz"), audio?.channelCount && unit(audio.channelCount, "ch")))
    const suppression = audio?.suppressLocalAudioPlayback
    const localPlayback = suppression === true ? "Muted" : suppression === false ? "Playing locally" :
      stats.requestedMute ? "Mute requested" : undefined
    showStat("local-audio", localPlayback)
    showStat("queued", mb(stats.queuedBytes))
  }

  export function updateStreamStats(state: StreamStatus, uploadFailures: number) {
    const transfer = state.transfer ?? {}
    showStat("bitrate", unit(state.averageMbps, "Mbps"))
    showStat("window-size", join(unit(state.bufferSeconds, "s"), unit(state.segmentCount, "segments"),
      unit(state.targetSeconds, "s target")))
    showStat("segment", join(state.latest?.segment, unit(state.latest?.sampleSeconds, "s")))
    showStat("segment-age", unit(state.latest?.ageSeconds, "s ago"))
    showStat("ingested", join(mb(transfer.ingestedBytes), transfer.ingestedChunks != null && unit(transfer.ingestedChunks, "chunks") || undefined))
    showStat("upload-errors", transfer.uploadErrors == null ? undefined :
      transfer.uploadErrors + " server / " + uploadFailures + " browser")
    showStat("delivered", join(transfer.segmentsServed, mb(transfer.bytesServed)))
    showStat("delivery-errors", pair(transfer.missingSegments, transfer.interruptedSegments))
  }

  export function updatePlayback(playback: Playback | null) {
    if (playback?.speed == null) show("Kodi playback is unconfirmed for this stream.")
    else show(playback.speed === 0 ? "Paused on Kodi." : "Playing on Kodi.")
    const time = playback?.time
    const position = time && [time.hours, time.minutes, time.seconds].map(value => String(value || 0).padStart(2, "0")).join(":")
    showStat("kodi-state", playback?.speed != null ? "Speed " + playback.speed + "×" : "No data for this stream")
    showStat("kodi-position", join(position, playback?.cachePercent != null && playback.cachePercent + "% cache" || undefined))
    showStat("kodi-video", join(resolution(playback?.video), playback?.fps && unit(playback.fps, "FPS"), playback?.videoDecoder || playback?.video?.codec))
    showStat("kodi-audio", join(playback?.audioDecoder || playback?.audio?.codec, playback?.audioSampleRate && unit(playback.audioSampleRate, "Hz"), playback?.audioLayout || unit(playback?.audio?.channels, "ch")))
  }

  export function clearPlayback() {
    for (const id of ["kodi-state", "kodi-position", "kodi-video", "kodi-audio"] as const) showStat(id)
  }

  export function release() {
    clearPlayback()
    showStat("kodi-state", "Capture stopped")
    showStat("captured-video")
    showStat("captured-audio")
    showStat("local-audio", "Capture released")
    showStat("segment-age")
    showStat("queued", mb(0))
  }
}
