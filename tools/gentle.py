"""PC를 쓰는 동안 방해하지 않게: 우선순위 최저, CPU 적게, 일한 만큼 쉬기"""
import ctypes
import os
import sys
import time

CPUS = int(os.getenv("GENTLE_CPUS", "2"))
for v in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
    os.environ[v] = str(CPUS)
if sys.platform == "win32":
    k = ctypes.windll.kernel32
    k.GetCurrentProcess.restype = ctypes.c_void_p
    k.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    k.SetProcessAffinityMask.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
    h = k.GetCurrentProcess()
    k.SetPriorityClass(h, 0x40)  # IDLE: 다른 프로그램이 CPU를 쓰면 양보
    n = os.cpu_count() or 4
    k.SetProcessAffinityMask(h, sum(1 << (n - 1 - i) for i in range(CPUS)))
REST = float(os.getenv("GENTLE_REST", "2.0"))  # 일한 시간의 몇 배를 쉴지


def rest(worked):
    time.sleep(min(5.0, worked * REST))
