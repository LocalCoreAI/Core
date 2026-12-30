"""Builds strata-vision-hip.exe, the image reader for Radeon RX 9000 cards, from the unchanged PolyStrata source.

    python tools/build_gpu_reader.py POLYSTRATA ROCM OUTPUT_EXE

POLYSTRATA is a PolyStrata checkout or installation. ROCM is the folder of AMD's `rocm_sdk_core` package (7.14 was used), which has the compiler but
not the developer files of hipBLAS. The reader needs four of its functions, so they are declared here. Needs Visual Studio's C++ build tools.
At run time the reader takes hipBLAS and the HIP runtime from the engine's own `rocm/bin`, which Core puts on its search path.
"""
import concurrent.futures
import os
import subprocess
import sys
import tempfile
from pathlib import Path

FUNCTIONS = ("hipblasCreate", "hipblasDestroy", "hipblasGemmEx", "hipblasGemmStridedBatchedEx")
# The values are those of hipBLAS 3 with HIPBLAS_V2, as its hipblasGemmEx checks them.
HEADER = """#pragma once
#include <hip/hip_runtime.h>
extern "C" {
typedef void* hipblasHandle_t;
typedef enum { HIPBLAS_STATUS_SUCCESS = 0, HIPBLAS_STATUS_UNKNOWN = 11 } hipblasStatus_t;
typedef enum { HIPBLAS_OP_N = 111, HIPBLAS_OP_T = 112, HIPBLAS_OP_C = 113 } hipblasOperation_t;
typedef enum { HIPBLAS_COMPUTE_16F = 0, HIPBLAS_COMPUTE_32F = 2 } hipblasComputeType_t;
typedef enum { HIPBLAS_GEMM_DEFAULT = 160 } hipblasGemmFlags_t;
__declspec(dllimport) hipblasStatus_t hipblasCreate(hipblasHandle_t*);
__declspec(dllimport) hipblasStatus_t hipblasDestroy(hipblasHandle_t);
__declspec(dllimport) hipblasStatus_t hipblasGemmEx(hipblasHandle_t, hipblasOperation_t, hipblasOperation_t, int m, int n, int k, const void* alpha,
    const void* A, hipDataType, int lda, const void* B, hipDataType, int ldb, const void* beta, void* C, hipDataType, int ldc,
    hipblasComputeType_t, hipblasGemmFlags_t);
__declspec(dllimport) hipblasStatus_t hipblasGemmStridedBatchedEx(hipblasHandle_t, hipblasOperation_t, hipblasOperation_t, int m, int n, int k,
    const void* alpha, const void* A, hipDataType, int lda, long long sa, const void* B, hipDataType, int ldb, long long sb, const void* beta,
    void* C, hipDataType, int ldc, long long sc, int batch, hipblasComputeType_t, hipblasGemmFlags_t);
}
"""
PLAIN = "gguf_lite vit_geometry image_prep vit_ref own_reader vit_cpu cpu_ops cpu_kernels_scalar cpu_kernels_sse41 cpu_kernels_avx cpu_kernels_avx2 cpu_kernels_avx512 cpu_kernels_neon".split()
AVX2 = ["-mavx2", "-mfma", "-mf16c"]
FLAGS = {"vit_ref": AVX2[:2], "cpu_kernels_sse41": ["-msse4.1"], "cpu_kernels_avx": ["-mavx"], "cpu_kernels_avx2": AVX2,
         "cpu_kernels_avx512": [*AVX2, "-mavx512f", "-mavx512bw", "-mavx512dq", "-mavx512vl"]}


def main(source: Path, rocm: Path, output: Path):
    tower, tools = source/"terminal/tools/vision/own", rocm/"lib/llvm/bin"
    where = Path(os.environ["ProgramFiles(x86)"])/"Microsoft Visual Studio/Installer/vswhere.exe"
    studio = subprocess.run([where, "-latest", "-products", "*", "-property", "installationPath"], capture_output=True, text=True, check=True).stdout.strip()
    lines = subprocess.run(f'"{studio}\\VC\\Auxiliary\\Build\\vcvars64.bat" >nul && set', shell=True, capture_output=True, text=True, check=True).stdout.splitlines()
    env = dict(line.split("=", 1) for line in lines if "=" in line)

    def run(command):
        done = subprocess.run([str(part) for part in command], capture_output=True, text=True, env=env)
        if done.returncode:
            sys.exit(f"{command[-1]}\n{done.stdout}{done.stderr}")

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        build = Path(folder)
        (build/"hipblas").mkdir()
        (build/"hipblas/hipblas.h").write_text(HEADER)
        (build/"hipblas.def").write_text("LIBRARY hipblas.dll\nEXPORTS\n" + "\n".join(FUNCTIONS) + "\n")
        run([tools/"llvm-dlltool.exe", "-m", "i386:x86-64", "-d", build/"hipblas.def", "-l", build/"hipblas.lib"])
        base = [tools/"clang++.exe", "-c", "-O3", "-DNDEBUG", "-std=c++17", "-D_CRT_SECURE_NO_WARNINGS", "-fms-runtime-lib=static", f"-ffile-prefix-map={source.as_posix()}=polystrata",
                "-I", tower, "-I", source/"engine/third_party/stb", "-I", source/"engine/include", "-I", build, "-I", rocm/"include",
                "-DSTRATA_VIT_GPU", "-DSTRATA_VIT_HIP", "-D__HIP_PLATFORM_AMD__=1", "-DSTRATA_VISION_HIP", '-DSTRATA_VISION_HIP_ARCHS="gfx1200,gfx1201"']
        jobs = [[*base, *FLAGS.get(name, []), (tower/f"{name}.cpp").as_posix(), "-o", build/f"{name}.obj"] for name in PLAIN]
        jobs.append([*base, (tower.parent/"strata_vision.cpp").as_posix(), "-o", build/"main.obj"])
        jobs.append([*base, "-x", "hip", "--offload-arch=gfx1200", "--offload-arch=gfx1201", f"--rocm-path={rocm}",
                     f"--rocm-device-lib-path={rocm/'lib/llvm/amdgcn/bitcode'}", (tower/"vit_gpu.cu").as_posix(), "-o", build/"vit_gpu.obj"])
        with concurrent.futures.ThreadPoolExecutor(6) as pool:
            list(pool.map(run, jobs))
        output.parent.mkdir(parents=True, exist_ok=True)
        run([tools/"clang++.exe", "-fuse-ld=lld", "-fms-runtime-lib=static", *build.glob("*.obj"), build/"hipblas.lib", rocm/"lib/amdhip64.lib", "-ldelayimp",
             "-lkernel32", "-Wl,/delayload:hipblas.dll", "-Wl,/delayload:amdhip64_7.dll", "-o", output])
    print(f"Built {output}, {output.stat().st_size:,} bytes")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    main(*(Path(part).resolve() for part in sys.argv[1:]))
