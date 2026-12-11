namespace Dashboard {
  const pair = (first: Stat, second: Stat) => first != null && second != null ? first + " / " + second : undefined

  const join = (...values: (Stat | false)[]) => values.filter(value => value != null && value !== "" && value !== false && value !== "—").join(" · ") || undefined
  const mb = (bytes?: number | null) => bytes == null ? undefined : (bytes / 1_000_000).toFixed(2) + " MB"

  export function reset() {
    for (const id of STAT_IDS) showStat(id)
  }

  export function uploadFailure(count: number) {
    showStat("upload-errors", count + " in browser")
  }

  export function updateCaptureStats(active: CaptureSession) {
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
    showStat("queued", mb(active.uploads.bytes))
  }

  export function updateStreamStats(state: StreamStatus, active: CaptureSession) {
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
      transfer.uploadErrors + " server / " + active.uploads.failures + " browser")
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
    showStat("recorder-format")
    showStat("recorder-targets")
    showStat("queued", mb(0))
  }
}
