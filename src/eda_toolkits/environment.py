"""Explicit tool discovery and deployment checks."""
import hashlib
import math
import os
from pathlib import Path
import shutil
import subprocess
import time


GIB = 1024**3


def available_memory_bytes():
    for line in Path('/proc/meminfo').read_text().splitlines():
        if line.startswith('MemAvailable:'):
            return int(line.split()[1]) * 1024
    raise RuntimeError('host cannot report MemAvailable')


def cgroup_memory_limit_bytes():
    """Return the smallest hard memory limit in the current cgroup hierarchy."""
    limits = []
    for entry in Path('/proc/self/cgroup').read_text().splitlines():
        _, controllers, group = entry.split(':', 2)
        if not controllers:
            root, name = Path('/sys/fs/cgroup'), 'memory.max'
        elif 'memory' in controllers.split(','):
            root, name = Path('/sys/fs/cgroup/memory'), 'memory.limit_in_bytes'
        else:
            continue
        current = root / group.lstrip('/')
        for directory in (current, *current.parents):
            try:
                value = (directory / name).read_text().strip()
            except FileNotFoundError:
                value = 'max'
            if value != 'max' and int(value) < 1 << 60:
                limits.append(int(value))
            if directory == root:
                break
    return min(limits, default=None)


def memory_bytes_from_gib(memory_gib):
    if type(memory_gib) not in (int, float) or not math.isfinite(memory_gib) or memory_gib <= 0:
        raise ValueError('memory_gib must be a finite positive number')
    return math.ceil(memory_gib * GIB)


def require_eda_memory(*, memory_gib=None):
    """EF adapters wait for the declared task budget; native callers keep preflight."""
    available = available_memory_bytes()
    limit = cgroup_memory_limit_bytes()
    requested = os.environ.get("EDA_TASK_MEMORY_BYTES")
    if requested is not None:
        required = int(requested)
    elif memory_gib is not None:
        required = memory_bytes_from_gib(memory_gib)
    else:
        required = min(16 * GIB, limit) if limit is not None else 16 * GIB
    if required <= 0:
        raise RuntimeError('new EDA work requires a positive memory budget')
    if limit is not None and required > limit:
        raise RuntimeError(f'new EDA work paused: cgroup memory limit {limit} bytes is below '
                           f'the required {required} bytes')
    if requested is not None:
        if available < required:
            print(
                f"[memory] waiting for declared EF budget: required={required} available={available}",
                flush=True,
            )
            while available < required:
                # EF owns the original task deadline and cancellation. This
                # adapter process waits without launching native EDA work.
                time.sleep(1)
                available = available_memory_bytes()
            print(f"[memory] declared EF budget available: {available}", flush=True)
        return available
    if available < required:
        raise RuntimeError(f'new EDA work paused: less than {required / GIB:g} GiB available memory')
    return available


def doctor(config):
    image = Path(config['orfs_image']).resolve()
    runtime = shutil.which(config.get('container_runtime', 'apptainer'))
    binary = Path(config['openroad_bin']).resolve()
    if not runtime or not image.is_file() or not os.access(binary, os.X_OK):
        raise ValueError('tool configuration requires executable runtime/OpenROAD and an existing ORFS image')
    checked = {}
    for name, command in {
        'openroad': [str(binary), '-version'],
        'yosys': [runtime, 'exec', '--cleanenv', '--containall', str(image),
                  '/OpenROAD-flow-scripts/tools/install/yosys/bin/yosys', '-V'],
        'klayout': [runtime, 'exec', '--cleanenv', '--containall', str(image), 'klayout', '-v'],
    }.items():
        result = subprocess.run(command, capture_output=True, text=True, timeout=30,
                                env={**os.environ,'EDA_ORFS_IMAGE':str(image)})
        checked[name] = {'command': command, 'exit_code': result.returncode,
                         'version_output': result.stdout + result.stderr}
    with image.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'tools': checked, 'image': str(image), 'image_sha256': digest,
            'available_memory_bytes': available_memory_bytes(),
            'passed': all(row['exit_code'] == 0 for row in checked.values())}
