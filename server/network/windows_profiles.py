"""Read-only Windows Network List Manager identity for private, connected adapters."""
import ctypes as c
import uuid
from contextlib import contextmanager


def private_ids():
    """Map adapter GUID to the current network GUID. Never use a display name as trust."""
    ole = c.OleDLL("ole32")
    ptr = c.c_void_p
    guid = c.c_ubyte * 16

    def clsid(code):
        return guid.from_buffer_copy(uuid.UUID(code + "-570F-4A9B-8D69-199FDBA5723B").bytes_le)

    def invoke(obj, slot, *args):
        # netlistmgr.h dual interfaces. Slots 0..6 are IUnknown and IDispatch.
        if not obj.value:
            raise OSError("Network interface unavailable")
        table = c.cast(obj, c.POINTER(c.POINTER(ptr))).contents
        call = c.WINFUNCTYPE(c.c_long, ptr, *(type(arg) for arg in args))(table[slot])
        result = call(obj, *args)
        if result < 0:
            raise OSError("Network query failed")
        return result

    @contextmanager
    def reference():
        value = ptr()
        try:
            yield value
        finally:
            if value.value:
                invoke(value, 2)  # Release

    ole.CoInitializeEx(None, 0)
    try:
        result = {}
        with reference() as manager, reference() as items:
            ole.CoCreateInstance(c.byref(clsid("DCB00C01")), None, 23,
                                 c.byref(clsid("DCB00000")), c.byref(manager))
            invoke(manager, 9, c.pointer(items))  # GetNetworkConnections
            while True:
                with reference() as connection, reference() as network:
                    fetched = c.c_ulong()
                    if invoke(items, 8, c.c_ulong(1), c.pointer(connection), c.pointer(fetched)):
                        break
                    connected = c.c_short()
                    invoke(connection, 9, c.pointer(connected))  # get_IsConnected
                    if not connected.value:
                        continue
                    adapter, identity, category = guid(), guid(), c.c_int()
                    invoke(connection, 12, c.pointer(adapter))  # GetAdapterId
                    invoke(connection, 7, c.pointer(network))  # GetNetwork
                    invoke(network, 18, c.pointer(category))  # GetCategory
                    invoke(network, 11, c.pointer(identity))  # GetNetworkId
                    key = str(uuid.UUID(bytes_le=bytes(adapter)))
                    if category.value != 1 or not any(identity) or key in result:
                        result[key] = None  # Ambiguous, domain or public.
                    else:
                        result[key] = str(uuid.UUID(bytes_le=bytes(identity)))
        return {k: v for k, v in result.items() if v}
    finally:
        ole.CoUninitialize()
