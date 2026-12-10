from ctypes import CDLL, POINTER, Structure, byref, c_double, c_int32, c_size_t, c_uint32, c_void_p
from functools import lru_cache


class CGPoint(Structure):
    _fields_ = [("x", c_double), ("y", c_double)]


@lru_cache(maxsize=1)
def core_graphics():
    library = CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    library.CGGetDisplaysWithPoint.argtypes = [CGPoint, c_uint32, POINTER(c_uint32), POINTER(c_uint32)]
    library.CGGetDisplaysWithPoint.restype = c_int32
    library.CGDisplayCopyDisplayMode.argtypes = [c_uint32]
    library.CGDisplayCopyDisplayMode.restype = c_void_p
    library.CGDisplayModeGetWidth.argtypes = [c_void_p]
    library.CGDisplayModeGetWidth.restype = c_size_t
    library.CGDisplayModeGetPixelWidth.argtypes = [c_void_p]
    library.CGDisplayModeGetPixelWidth.restype = c_size_t
    library.CGDisplayModeRelease.argtypes = [c_void_p]
    library.CGDisplayModeRelease.restype = None
    return library


def display_scale_at(x, y):
    library = core_graphics()
    display = c_uint32()
    count = c_uint32()
    if library.CGGetDisplaysWithPoint(CGPoint(x, y), 1, byref(display), byref(count)) or not count.value:
        raise OSError("Could not find the display.")
    mode = library.CGDisplayCopyDisplayMode(display)
    if not mode:
        raise OSError("Could not read the display mode.")
    try:
        width = library.CGDisplayModeGetWidth(mode)
        pixel_width = library.CGDisplayModeGetPixelWidth(mode)
        if not width or not pixel_width:
            raise OSError("Could not read the display scale.")
        return pixel_width / width
    finally:
        library.CGDisplayModeRelease(mode)
