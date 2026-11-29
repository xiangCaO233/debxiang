#!/bin/sh
# 在干净的 Debian 13 容器里安装 .deb 并核对 Windows 交叉编译能力。
set -eu
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install --no-install-recommends -y /packages/llvm-mingw_*.deb

prefix=/usr/lib/llvm-mingw
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
llvm-mingw-clang --version
llvm-mingw-clang++ --version
"$prefix/bin/lldb" --version
test "$(llvm-mingw-clang++ -dumpmachine)" = x86_64-w64-windows-gnu
test -r "$prefix/x86_64-w64-mingw32/bin/libc++.dll"
cmp "$prefix/x86_64-w64-mingw32/lib/libmsvcrt.a" "$prefix/x86_64-w64-mingw32/lib/libucrt.a"

# 验证完整上游包包含可链接的四种公开 Windows 目标，再覆盖 MMM 常用的 x64 路径。
cat > targets.c <<'C'
#include <windows.h>
int main(void) { return GetCurrentProcessId() == 0; }
C
for arch in i686 x86_64 armv7 aarch64; do
    "$prefix/bin/$arch-w64-mingw32-clang" targets.c -o "$arch.exe"
    "$prefix/bin/llvm-readobj" --file-headers "$arch.exe" | grep "^Format: COFF"
done

cat > native.cpp <<'CPP'
#include <filesystem>
#include <format>
#include <windows.h>
#ifndef _LIBCPP_VERSION
#error libc++ is required
#endif
#ifndef _UCRT
#error UCRT is required
#endif
int probe() {
    return std::filesystem::path(std::format("{}", GetCurrentProcessId())).empty();
}
CPP
cat > main.cpp <<'CPP'
int probe();
int main() { return probe(); }
CPP
printf '1 RCDATA { 0x1234 }\n' > app.rc
"$prefix/bin/x86_64-w64-mingw32-windres" app.rc app.res
llvm-mingw-clang++ -std=c++23 -flto=thin -c native.cpp -o native.o
"$prefix/bin/llvm-ar" qc libprobe.a native.o
"$prefix/bin/llvm-ranlib" libprobe.a
"$prefix/bin/llvm-nm" libprobe.a > symbols.txt
grep -q probe symbols.txt
llvm-mingw-clang++ -std=c++23 -flto=thin main.cpp libprobe.a app.res -o shared.exe
llvm-mingw-clang++ -std=c++23 -flto=thin -static main.cpp libprobe.a app.res -o static.exe
"$prefix/bin/llvm-readobj" --coff-imports shared.exe > shared-imports.txt
"$prefix/bin/llvm-readobj" --coff-imports static.exe > static-imports.txt
grep -Fi 'Name: libc++.dll' shared-imports.txt
if grep -Fi 'Name: libc++.dll' static-imports.txt; then
    echo 'Static link unexpectedly imports libc++.dll' >&2
    exit 1
fi
grep -Ei 'Name: (api-ms-win-crt-|ucrtbase\.dll)' shared-imports.txt
echo 'LLVM-MinGW Debian installation and Windows smoke tests passed'
