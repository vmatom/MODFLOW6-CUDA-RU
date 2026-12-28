"""Discover Windows GPU devices and resolve a selection again in the solver process."""
import ctypes as ct
import uuid


def cuda_devices():
    try:
        lib = ct.WinDLL("nvcuda.dll", winmode=0x800)
    except FileNotFoundError:
        return

    def check(rc):
        if rc:
            raise RuntimeError(f"CUDA driver error {rc}")

    rc = lib.cuInit(0)
    if rc == 100:  # CUDA_ERROR_NO_DEVICE
        return
    check(rc)
    count = ct.c_int()
    check(lib.cuDeviceGetCount(ct.byref(count)))
    for i in range(count.value):
        device = ct.c_int()
        check(lib.cuDeviceGet(ct.byref(device), i))
        name, bus, uid = (ct.create_string_buffer(n) for n in (256, 32, 16))
        check(lib.cuDeviceGetName(name, len(name), device))
        check(lib.cuDeviceGetUuid(uid, device))
        check(lib.cuDeviceGetPCIBusId(bus, len(bus), device))
        key = "GPU-" + str(uuid.UUID(bytes=uid.raw))
        yield dict(id="cuda:" + key, name=name.value.decode(errors="replace"),
                   backend="cuda", bus=bus.value.decode().split(":", 1)[-1], index=i), None


def amd_devices():
    try:
        from opencl_amd import compatible_devices, cl, info
    except FileNotFoundError:
        return

    for i, device in enumerate(compatible_devices()):
        def query(code, size):
            data = ct.create_string_buffer(size)
            if cl.clGetDeviceInfo(device, code, size, data, None) == 0:
                return data.raw
            return b""

        # Only offer GPUs that are available and can compile the OpenCL kernels.
        if not all(any(query(code, 4)) for code in (0x1027, 0x1028)):
            continue
        chip = info(device, 0x102B)
        board = "AMD"
        bus = ""
        if "cl_amd_device_attribute_query" in info(device, 0x1030).split():
            board = info(device, 0x4038)
            topology = query(0x4037, 24)  # cl_device_topology_amd.pcie
            if int.from_bytes(topology[:4], "little") == 1:
                bus = f"{topology[21]:02x}:{topology[22]:02x}.{topology[23]}"
        uid = query(0x106A, 16)  # cl_khr_device_uuid, optional
        if any(uid):
            key = str(uuid.UUID(bytes=uid))
        elif bus:
            key = "pci-" + bus
        else:
            # Reject ambiguous duplicate names in discover(), never guess by enumeration order.
            key = "name-" + (board + "/" + chip).encode().hex()
        yield dict(id="opencl:" + key, name=f"{board} ({chip})", backend="opencl",
                   bus=bus, index=i), device


def discover(backend=None):
    candidates, issues = [], []
    for kind, enum in (("cuda", cuda_devices), ("opencl", amd_devices)):
        if backend and kind != backend:
            continue
        try:
            candidates.extend(enum())
        except (OSError, RuntimeError, ImportError, AttributeError) as error:
            if str(error) != "OpenCL error -1001":  # No OpenCL platforms.
                issues.append(f"{'CUDA' if kind == 'cuda' else 'OpenCL'} device scan failed. Check the driver.")
    ids = [item["id"] for item, _ in candidates]
    if len(set(ids)) < len(ids):
        issues.append("Some GPUs have no unique hardware ID and cannot be selected.")
        candidates = [pair for pair in candidates if ids.count(pair[0]["id"]) == 1]
    return candidates, issues


def inventory():
    pairs, issues = discover()
    return dict(devices=[item for item, _ in pairs], warnings=issues)


def resolve(choice):
    """Return metadata and the process-local OpenCL handle, if applicable."""
    if not choice:
        for kind in ("cuda", "opencl"):
            pairs, _ = discover(kind)
            if pairs:
                return pairs[0]
        raise RuntimeError("No compatible GPU found. Check the NVIDIA CUDA or AMD OpenCL FP64 driver.")
    kind = choice.partition(":")[0]
    if kind not in ("cuda", "opencl"):
        raise ValueError("Invalid GPU selection. Use --list-devices to see the available GPUs.")
    pairs, issues = discover(kind)
    for item, handle in pairs:
        if choice in (item["id"], f"{kind}:{item['index']}"):
            return item, handle
    raise RuntimeError("The selected GPU is unavailable. Refresh the list and select a GPU again."
                       + "".join(" " + msg for msg in issues))
