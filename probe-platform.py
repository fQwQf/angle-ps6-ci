"""Query the standalone Metal EGL display without the ANGLE test fixture."""
import ctypes as c
import sys

egl = c.CDLL(sys.argv[1])
egl.eglGetPlatformDisplay.argtypes = [c.c_uint, c.c_void_p, c.POINTER(c.c_ssize_t)]
egl.eglGetPlatformDisplay.restype = c.c_void_p
egl.eglInitialize.argtypes = [c.c_void_p, c.POINTER(c.c_int), c.POINTER(c.c_int)]
attrs = (c.c_ssize_t * 3)(0x3203, 0x3489, 0x3038)  # ANGLE backend type, Metal, EGL_NONE
print("Calling eglGetPlatformDisplay", flush=True)
display = egl.eglGetPlatformDisplay(0x3202, None, attrs)
print(f"Display returned: {bool(display)}, EGL error: {egl.eglGetError():#x}", flush=True)
if not display:
    sys.exit(1)
major, minor = c.c_int(), c.c_int()
print("Calling eglInitialize", flush=True)
ok = egl.eglInitialize(display, c.byref(major), c.byref(minor))
print(f"Initialized: {ok}, EGL {major.value}.{minor.value}, error: {egl.eglGetError():#x}", flush=True)
sys.exit(0 if ok else 1)
