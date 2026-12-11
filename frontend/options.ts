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
    ...(TabVideo.reportsNativeTabSize()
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

function estimatedMediaBytes(options: StreamOptions["server"]): number {
  const seconds = Math.max(options.segmentSeconds, options.keyframeMs / 1000)
  const liveAndRetained = options.playlistSize + (options.playlistSize + 1)
  return (liveAndRetained + 1) * seconds * (options.videoBitsPerSecond + options.audioBitsPerSecond) / 8
}
