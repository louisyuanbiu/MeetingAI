#!/usr/bin/env bash
# Run with bash on Ubuntu 24.04, from the repository or the extracted source kit.
# Only FFmpeg, x264 and zlib (for the synthetic PNG fixtures) are linked in.
set -euo pipefail
export LC_ALL=C

here=$(cd "$(dirname "$0")" && pwd)
out="$PWD/out"
mkdir -p "$out"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
src="$work/source"
prefix="$work/local"
mkdir -p "$src" "$prefix"/{include,lib}
jobs=$(nproc)
triplet=x86_64-w64-mingw32
packages=(build-essential gcc-mingw-w64-x86-64-win32 binutils-mingw-w64-x86-64
          nasm pkg-config curl ca-certificates bzip2 xz-utils)
sudo apt-get update -qq
sudo apt-get install -y --no-install-recommends "${packages[@]}"

# Reuse the exact archives supplied in FFmpeg-source.tar.xz when rebuilding.
fetch() {
    local file=$1 digest=$2 url
    shift 2
    if [[ -f "$here/$file" ]]; then
        cp "$here/$file" "$src/$file"
    else
        for url in "$@"; do
            if curl -fsSL --retry 2 --connect-timeout 20 --max-time 180 "$url" -o "$src/$file" &&
               echo "$digest  $src/$file" | sha256sum --check --status; then
                break
            fi
        done
    fi
    echo "$digest  $file" >> "$src/SHA256SUMS"
}

ff=ffmpeg-7.1.6
x=x264-0480cb05fa188d37ae87e8f4fd8f1aea3711f7ee
z=zlib-1.3.2
fetch "$ff.tar.xz" d1406dea139dba8b99409d78222272fe25fe30cc5dad7e11c70874f45e4ed17f \
    "https://ffmpeg.org/releases/$ff.tar.xz" \
    "https://distfiles.gentoo.org/distfiles/03/$ff.tar.xz"
fetch "$x.tar.bz2" f05c59f2e83d494c36307025dca2d3afc6b4d185f3a3453d06cc4fecd7094057 \
    "https://code.videolan.org/videolan/x264/-/archive/${x#x264-}/$x.tar.bz2" \
    "https://github.com/motrixapp/ffmpeg-static/releases/download/v9.0.2-motrix.8/$x.tar.bz2"
fetch "$z.tar.gz" bb329a0a2cd0274d05519d61c667c062e06990d72e125ee2dfa8de64f0119d16 \
    "https://github.com/madler/zlib/releases/download/v1.3.2/$z.tar.gz"
(cd "$src" && sha256sum -c SHA256SUMS)

cd "$work"
tar xf "$src/$ff.tar.xz"
tar xf "$src/$x.tar.bz2"
tar xf "$src/$z.tar.gz"
cp "$here/build-ffmpeg.sh" "$src/"
cp "$ff/COPYING.GPLv3" "$ff/LICENSE.md" "$src/"
cp "$x/COPYING" "$src/x264-COPYING"
cp "$z/LICENSE" "$src/zlib-LICENSE"
dpkg-query -W "${packages[@]}" > "$src/build-packages.txt"

export PKG_CONFIG_LIBDIR="$prefix/lib/pkgconfig"
unset PKG_CONFIG_PATH
(
    cd "$x"
    ./configure --prefix="$prefix" --host="$triplet" --cross-prefix="$triplet-" \
        --disable-cli --enable-static --bit-depth=8
    make -j"$jobs" install-lib-static
)
(
    cd "$z"
    make -j"$jobs" -f win32/Makefile.gcc PREFIX="$triplet-" libz.a
    cp libz.a "$prefix/lib/"
    cp zconf.h zlib.h "$prefix/include/"
)

cd "$ff"
./configure --target-os=mingw32 --arch=x86_64 --enable-cross-compile \
    --cross-prefix="$triplet-" --pkg-config=pkg-config --pkg-config-flags=--static \
    --extra-cflags="-I$prefix/include" --extra-ldflags="-L$prefix/lib -static" \
    --disable-shared --enable-static --disable-autodetect --disable-network \
    --disable-doc --disable-debug --disable-ffplay --disable-ffprobe \
    --disable-pthreads --enable-w32threads --disable-everything \
    --enable-gpl --enable-version3 --enable-libx264 --enable-zlib \
    --enable-protocol=file,pipe --enable-indev=gdigrab,lavfi \
    --enable-parser=h264,aac,mpegaudio,mjpeg,bmp,png \
    --enable-bsf=h264_mp4toannexb,aac_adtstoasc,extract_extradata \
    --enable-demuxer=concat,matroska,mov,h264,rawvideo,wav,aac,mp3,pcm_s16le \
    --enable-demuxer=image2,image2pipe,image_jpeg_pipe,image_png_pipe,image_bmp_pipe \
    --enable-muxer=matroska,mov,mp4,ipod,h264,rawvideo,wav,adts,mp3,pcm_s16le,image2,image2pipe,null \
    --enable-decoder=h264,rawvideo,wrapped_avframe,bmp,mjpeg,png,ppm,aac,mp3,mp3float,pcm_s16le,pcm_f32le \
    --enable-encoder=libx264,rawvideo,wrapped_avframe,bmp,mjpeg,png,ppm,aac,pcm_s16le,pcm_f32le \
    --enable-filter=amix,alimiter,aresample,aformat,anullsrc,sine,anull,atrim,asetpts,volume \
    --enable-filter=scale,setsar,settb,setpts,showinfo,select,format,fps,trim,crop,tile,drawbox \
    --enable-filter=blurdetect,metadata,gblur,color,testsrc,testsrc2,smptebars,realtime,null

# configure may silently disable a component if a prerequisite is missing.
for component in GDIGRAB_INDEV LAVFI_INDEV LIBX264_ENCODER PNG_DECODER AAC_ENCODER \
                 IPOD_MUXER MATROSKA_MUXER MOV_DEMUXER BLURDETECT_FILTER METADATA_FILTER; do
    grep -qx "#define CONFIG_$component 1" config_components.h || {
        echo "Missing FFmpeg component: $component" >&2
        exit 1
    }
done
make -j"$jobs" ffmpeg.exe
"$triplet-objdump" -p ffmpeg.exe | awk '/DLL Name:/ {print $3}' > "$src/imports.txt"
if grep -Eiq '^(lib|zlib|x264|av(codec|filter|format|device|util)|sw(scale|resample))' "$src/imports.txt"; then
    cat "$src/imports.txt" >&2
    exit 1
fi

cp ffmpeg.exe "$out/"
cp COPYING.GPLv3 "$out/FFmpeg-GPL.txt"
cp config.h config_components.h "$src/"
tar -C "$work" -cJf "$out/FFmpeg-source.tar.xz" source
