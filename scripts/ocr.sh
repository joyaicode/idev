#!/usr/bin/env bash
# ocr: read the text in an image with the OCR macOS already ships.
#
#   bash scripts/ocr.sh <image> [image ...]
#   IDEV_OCR_LANGS="zh-Hans,en-US" bash scripts/ocr.sh <image>
#
# Uses the Vision framework through a small Swift program, compiled once into
# a cache directory and reused. No account, no network, no install: the
# machine needs only the Xcode command line tools (`swiftc`). On a machine
# without them it says so and exits 3, so the caller can fall back to
# reading the image itself.
#
# Prints one line per recognised line of text, each image's text separated
# by a "--- <path>" header when several are given.
#
# Exit: 0 text printed (possibly empty), 2 an image could not be read,
#       3 this machine cannot build the reader.
set -uo pipefail

LANGS="${IDEV_OCR_LANGS:-zh-Hans,en-US}"
CACHE="${IDEV_OCR_CACHE:-${TMPDIR:-/tmp}/idev-ocr}"
BIN="${CACHE}/ocr"

if [ "$#" -eq 0 ]; then
  sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'
  exit 1
fi

if ! command -v swiftc >/dev/null 2>&1; then
  echo "ocr: no swiftc on this machine (install the Xcode command line tools), read the image directly instead" >&2
  exit 3
fi

if [ ! -x "${BIN}" ] || [ "$0" -nt "${BIN}" ]; then
  mkdir -p "${CACHE}"
  SRC="${CACHE}/ocr.swift"
  cat > "${SRC}" <<'SWIFT'
import AppKit
import Foundation
import Vision

var langs: [String] = []
if let set = ProcessInfo.processInfo.environment["OCR_LANGS"] {
  langs = set.split(separator: ",").map(String.init)
}
var status: Int32 = 0
for path in CommandLine.arguments.dropFirst() {
  guard let image = NSImage(contentsOfFile: path),
        let tiff = image.tiffRepresentation,
        let rep = NSBitmapImageRep(data: tiff),
        let cg = rep.cgImage else {
    FileHandle.standardError.write("ocr: cannot read \(path)\n".data(using: .utf8)!)
    status = 2
    continue
  }
  let request = VNRecognizeTextRequest()
  request.recognitionLevel = .accurate
  request.usesLanguageCorrection = true
  if !langs.isEmpty { request.recognitionLanguages = langs }
  do {
    try VNImageRequestHandler(cgImage: cg, options: [:]).perform([request])
  } catch {
    FileHandle.standardError.write("ocr: \(path): \(error)\n".data(using: .utf8)!)
    status = 2
    continue
  }
  if CommandLine.arguments.count > 2 { print("--- \(path)") }
  for line in (request.results ?? []).compactMap({ $0.topCandidates(1).first?.string }) {
    print(line)
  }
}
exit(status)
SWIFT
  if ! OCR_LANGS="${LANGS}" swiftc -O "${SRC}" -o "${BIN}.new" 2>"${CACHE}/build.err"; then
    tail -5 "${CACHE}/build.err" >&2
    echo "ocr: could not build the reader; read the image directly instead" >&2
    exit 3
  fi
  mv "${BIN}.new" "${BIN}"
  rm -f "${SRC}" "${CACHE}/build.err"
fi

exec env OCR_LANGS="${LANGS}" "${BIN}" "$@"
