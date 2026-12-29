#!/bin/bash
# 编译安卓版随包的 FFmpeg（arm64，一个可执行文件，装进安装包时叫 libffmpeg.so）。
#
# 普通合并、提取 M4A 都不重新编码。仅用户选了 MP3 才用 libmp3lame 转码。
# 禁用网络，不开 --enable-gpl / --enable-nonfree。依赖源码及许可见 notices/android.txt。
#
# 在 MSYS2 的 MSYS 环境里运行（要有 make、diffutils）：
#   bash tools/android_ffmpeg/build.sh <FFmpeg 源码包 .tar.xz> <安卓 NDK 目录> <输出目录（绝对路径，不含空格）> <lame-3.100.tar.gz>
# 输出：<输出目录>/libffmpeg.so 和 build-info.txt（版本、配置、编译器、摘要）。
set -euo pipefail
SRC_TAR=$(cygpath -u "$1"); NDK=$(cygpath -m "$2"); OUT=$(cygpath -u "$3")
API=29                                  # 和安装包的 minSdk 一致
LAME=$(cygpath -u "$4")
[ "$(sha256sum "$LAME" | cut -c1-64)" = ddfe36cab873794038ae2c1210557ad34857a4b6bdc515785d1da9e175b1da1e ] || exit 1
mkdir -p "$OUT"
WORK=$(mktemp -d "$OUT/work-XXXXXX")
TC="$NDK/toolchains/llvm/prebuilt/windows-x86_64"
tar -xf "$LAME" -C "$WORK"
cd "$WORK"/lame-3.100
CC="$TC/bin/clang.exe --target=aarch64-linux-android$API" AR="$TC/bin/llvm-ar.exe" RANLIB="$TC/bin/llvm-ranlib.exe" \
  CFLAGS="-Os -fPIC -ffunction-sections -fdata-sections" ./configure --build=x86_64-pc-msys --host=aarch64-linux-android \
  --disable-frontend --disable-decoder --disable-shared --enable-static --disable-dependency-tracking > "$OUT/lame-configure.log" 2>&1 || { tail -30 "$OUT/lame-configure.log"; exit 1; }
make -C libmp3lame -j"$(nproc)" > "$OUT/lame-make.log" 2>&1 || { tail -40 "$OUT/lame-make.log"; exit 1; }
mkdir -p "$WORK/prefix/include/lame" "$WORK/prefix/lib"
cp include/lame.h "$WORK/prefix/include/lame/"
cp libmp3lame/.libs/libmp3lame.a "$WORK/prefix/lib/"
tar -xf "$SRC_TAR" -C "$WORK"
cd "$WORK"/ffmpeg-*/
CONFIG=(
  --target-os=android --arch=aarch64 --cpu=armv8-a --enable-cross-compile
  --cc="$TC/bin/clang.exe --target=aarch64-linux-android$API"
  --cxx="$TC/bin/clang++.exe --target=aarch64-linux-android$API"
  --ar="$TC/bin/llvm-ar.exe" --nm="$TC/bin/llvm-nm.exe" --ranlib="$TC/bin/llvm-ranlib.exe" --strip="$TC/bin/llvm-strip.exe"
  --sysroot="$TC/sysroot"
  --extra-cflags="-fPIE -ffunction-sections -fdata-sections"
  --extra-ldflags="-pie -Wl,--gc-sections -Wl,-z,max-page-size=16384"
  --disable-shared --enable-static --enable-pic --enable-small --disable-debug --disable-doc
  --disable-autodetect --disable-network --disable-everything
  --disable-ffplay --disable-ffprobe --disable-avdevice --disable-swscale
  --enable-ffmpeg --enable-libmp3lame --enable-encoder=libmp3lame
  --enable-filter=aresample,aformat,atrim,anull
  --extra-cflags="-I../prefix/include" --extra-ldflags="-L../prefix/lib"
  --enable-protocol=file,pipe
  --enable-demuxer=wav,mpegts,mov,matroska,aac,mp3,flac,ogg,flv,h264,hevc,concat
  --enable-muxer=mp4,mov,ipod,matroska,webm,adts,mp3,flac,ogg,opus,mpegts
  --enable-parser=h264,hevc,aac,aac_latm,mpegaudio,ac3,opus,vorbis,flac,vp9,av1,mpeg4video
  --enable-decoder=alac,pcm_s16le,pcm_s24le,pcm_f32le,mp2,aac,aac_latm,mp3,ac3,eac3,opus,vorbis,flac,h264,hevc,vp9,mpeg4
  --enable-bsf=aac_adtstoasc,h264_mp4toannexb,hevc_mp4toannexb,extract_extradata,vp9_superframe,vp9_superframe_split,av1_frame_merge
)
./configure "${CONFIG[@]}" > "$OUT/configure.log" 2>&1 || { tail -30 "$OUT/configure.log"; tail -40 ffbuild/config.log; exit 1; }
make -j"$(nproc)" > "$OUT/make.log" 2>&1 || { tail -40 "$OUT/make.log"; exit 1; }
cp ffmpeg "$OUT/libffmpeg.so"
"$TC/bin/llvm-strip.exe" "$(cygpath -m "$OUT/libffmpeg.so")"
{
  echo "FFmpeg $(cat RELEASE 2>/dev/null || cat VERSION)"
  echo "源码包 sha256: $(sha256sum "$SRC_TAR" | cut -c1-64)"
  echo "LAME 3.100 sha256: $(sha256sum "$LAME" | cut -c1-64)"
  echo "NDK: $(grep Pkg.Revision "$NDK/source.properties" | cut -d= -f2 | tr -d ' \r')，API $API，arm64-v8a"
  echo "许可: $(grep -m1 '^License:' "$OUT/configure.log" | cut -d' ' -f2-)"
  echo "配置: ${CONFIG[*]}"
  echo "libffmpeg.so sha256: $(sha256sum "$OUT/libffmpeg.so" | cut -c1-64)，$(stat -c %s "$OUT/libffmpeg.so") 字节"
} | sed "s#$TC#<NDK 工具链>#g" > "$OUT/build-info.txt"
cat "$OUT/build-info.txt"
