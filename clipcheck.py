#!/usr/bin/env python3
"""Local technical preflight for edited video. No network, uploads, or media modification."""
from __future__ import annotations
import argparse
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

VERSION = '0.1.0'
HDR_MODES = {'arib-std-b67': 'HLG', 'smpte2084': 'PQ'}
SDR_TRANSFERS = {'bt709', 'smpte170m', 'smpte240m', 'gamma22', 'gamma28', 'iec61966-2-1', 'iec61966-2-4', 'bt1361e', 'bt2020-10', 'bt2020-12'}
MISSING = {'', 'unknown', 'unspecified', 'reserved', 'n/a', 'N/A', None}


def number(value):
    try:
        f = float(value)
        return f if math.isfinite(f) else None
    except (ValueError, TypeError):
        return None


def fraction(value):
    try:
        f = Fraction(str(value).replace(':', '/'))
        return f if f > 0 else None
    except (ValueError, ZeroDivisionError, TypeError):
        return None


def integer(value):
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def text_value(value):
    return None if value in MISSING else str(value)


def bit_depth(stream):
    """Use explicit metadata first, then common FFmpeg pixel-format spellings.
    Unknown pixel formats stay unknown rather than being classified as 8-bit.
    """
    explicit = integer(stream.get('bits_per_raw_sample'))
    if explicit and explicit > 0:
        return explicit
    pix = stream.get('pix_fmt', '')
    m = re.search(r'(?:p|gray)(9|10|12|14|16)(?:le|be)$', pix)
    if m:
        return int(m.group(1))
    m = re.fullmatch(r'p[024](10|12|16)(?:le|be)', pix)
    if m:
        return int(m.group(1))
    if pix in {'yuv420p', 'yuv422p', 'yuv444p', 'yuv440p', 'yuv411p', 'yuv410p', 'yuvj420p', 'yuvj422p', 'yuvj444p', 'yuvj440p', 'nv12', 'nv21', 'yuyv422', 'uyvy422', 'rgb24', 'bgr24', 'rgba', 'bgra', 'argb', 'abgr', 'gbrp', 'gray', 'gray8'}:
        return 8
    return None


def describe_video(s):
    w, h = integer(s.get('width')), integer(s.get('height'))
    sar = fraction(s.get('sample_aspect_ratio'))
    valid_sar = sar or Fraction(1)
    rotation = 0.0
    for side in s.get('side_data_list', []):
        val = number(side.get('rotation'))
        if val is not None:
            rotation = val
            break
    else:
        rotation = number(s.get('tags', {}).get('rotate')) or 0.0
    # Normalize modulo 360 so 270 and -90 encode the same rotation.
    rotation = (rotation + 180) % 360 - 180
    ratio = None
    if w and h and w > 0 and h > 0:
        ratio = float(Fraction(w, h) * valid_sar)
        if abs(abs(rotation) - 90) < 0.5:
            ratio = 1 / ratio
        elif abs(rotation) >= 0.5 and abs(abs(rotation) - 180) >= 0.5:
            # Arbitrary rotations require a display transform, not just swapping axes.
            ratio = None
    orientation = 'unknown' if ratio is None else ('square' if abs(ratio - 1) <= 0.03 else 'vertical' if ratio < 1 else 'horizontal')
    trc = text_value(s.get('color_transfer'))
    mode = HDR_MODES.get(trc, 'SDR' if trc in SDR_TRANSFERS else 'UNKNOWN')
    sides = [str(x.get('side_data_type', '')) for x in s.get('side_data_list', []) if x.get('side_data_type')]
    return {
        'stream_index': s.get('index'), 'codec': s.get('codec_name'), 'codec_tag': s.get('codec_tag_string'),
        'width': w, 'height': h, 'sample_aspect_ratio': str(sar) if sar else None,
        'rotation_degrees': rotation, 'display_aspect_ratio': ratio, 'orientation': orientation,
        'avg_frame_rate': str(fraction(s.get('avg_frame_rate'))) if fraction(s.get('avg_frame_rate')) else None,
        'nominal_frame_rate': str(fraction(s.get('r_frame_rate'))) if fraction(s.get('r_frame_rate')) else None,
        'time_base': str(fraction(s.get('time_base'))) if fraction(s.get('time_base')) else None,
        'duration_seconds': number(s.get('duration')), 'pixel_format': s.get('pix_fmt'),
        'hdr': {'mode': mode, 'transfer': trc, 'primaries': text_value(s.get('color_primaries')),
                'matrix': text_value(s.get('color_space')), 'range': text_value(s.get('color_range')),
                'bit_depth': bit_depth(s), 'dolby_vision_stream_signal': any('dovi' in a.lower() or 'dolby vision' in a.lower() for a in sides),
                'stream_side_data_types': sides}
    }


def describe_media(raw, filename):
    streams = raw.get('streams', [])
    videos = [s for s in streams if s.get('codec_type') == 'video' and not s.get('disposition', {}).get('attached_pic')]
    audio = [s for s in streams if s.get('codec_type') == 'audio']
    fmt = raw.get('format', {})
    v = describe_video(videos[0]) if videos else None
    duration = number(fmt.get('duration'))
    if duration is None and v:
        duration = v['duration_seconds']
    return {'filename': filename, 'container': fmt.get('format_name'), 'duration_seconds': duration,
            'video_count': len(videos), 'video': v,
            'audio': [{'stream_index': s.get('index'), 'codec': s.get('codec_name'), 'channels': integer(s.get('channels')),
                       'sample_rate_hz': integer(s.get('sample_rate')), 'duration_seconds': number(s.get('duration'))} for s in audio]}


class ToolFailure(Exception):
    pass


def run_tool(cmd, timeout):
    """No shell; disable locale-dependent numbers. Timeout is per subprocess."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, errors='replace', timeout=timeout,
                              env={**os.environ, 'LC_ALL': 'C', 'LANG': 'C'})
    except subprocess.TimeoutExpired as e:
        raise ToolFailure(f'{Path(cmd[0]).name} timed out after {timeout:g}s') from e
    except OSError as e:
        raise ToolFailure(f'{Path(cmd[0]).name} could not run ({type(e).__name__})') from e


def probe(path, timeout):
    p = run_tool(['ffprobe', '-v', 'error', '-protocol_whitelist', 'file,pipe', '-show_streams', '-show_format', '-of', 'json', '-i', str(path)], timeout)
    if p.returncode:
        raise ToolFailure(f'ffprobe returned exit {p.returncode}; invalid, unsupported, or unreadable local media')
    try:
        return describe_media(json.loads(p.stdout), path.name)
    except (json.JSONDecodeError, TypeError, AttributeError) as e:
        raise ToolFailure('ffprobe did not return valid stream metadata') from e


def decode(path, timeout):
    p = run_tool(['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error', '-xerror', '-err_detect', 'explode',
                  '-protocol_whitelist', 'file,pipe', '-i', str(path), '-map', '0:v?', '-map', '0:a?', '-f', 'null', '-'], timeout)
    if p.returncode:
        raise ToolFailure(f'full FFmpeg video/audio decode returned exit {p.returncode}')


def parse_audio(log, index):
    float_token = r'([+-]?(?:\d+(?:\.\d+)?|inf))'
    integrated = re.findall(r'\bI:\s*'+float_token+r'\s*LUFS', log, flags=re.I)
    peaks = re.findall(r'\bPeak:\s*'+float_token+r'\s*dBFS', log, flags=re.I)
    ranges = re.findall(r'\bsilence_end:\s*([\d.eE+-]+)\s*\|\s*silence_duration:\s*([\d.eE+-]+)', log)
    intervals = []
    for end, length in ranges:
        e, d = number(end), number(length)
        if e is not None and d is not None and d >= 0:
            intervals.append({'start_seconds': round(max(0.0, e-d), 6), 'end_seconds': round(e, 6), 'duration_seconds': round(d, 6)})
    return {'stream_index': index, 'status': 'pass' if integrated and peaks else 'incomplete',
            'integrated_lufs': number(integrated[-1]) if integrated else None,
            'true_peak_dbfs': number(peaks[-1]) if peaks else None,
            'silence_intervals': intervals, 'silence_total_seconds': round(sum(x['duration_seconds'] for x in intervals), 6)}


def analyze_audio(path, index, timeout, silence_db, silence_seconds):
    p = run_tool(['ffmpeg', '-hide_banner', '-nostdin', '-nostats', '-v', 'info', '-protocol_whitelist', 'file,pipe',
                  '-i', str(path), '-map', f'0:{index}', '-vn', '-af', f'silencedetect=n={silence_db:g}dB:d={silence_seconds:g},ebur128=peak=true:framelog=verbose', '-f', 'null', '-'], timeout)
    if p.returncode:
        raise ToolFailure(f'FFmpeg audio analysis returned exit {p.returncode} for stream {index}')
    return parse_audio(p.stderr, index)


def check_cfr(path, video, timeout):
    p = run_tool(['ffprobe', '-v', 'error', '-protocol_whitelist', 'file,pipe', '-select_streams', str(video['stream_index']),
                  '-show_packets', '-show_entries', 'packet=pts,duration', '-of', 'json', '-i', str(path)], timeout)
    if p.returncode:
        raise ToolFailure('ffprobe could not inspect video packet timestamps')
    try:
        packets = json.loads(p.stdout)['packets']
        pts = [int(x['pts']) for x in packets if 'pts' in x and x['pts'] != 'N/A']
    except (ValueError, TypeError, KeyError) as e:
        raise ToolFailure('packet timestamps not available') from e
    if len(pts) < 2 or len(pts) != len(packets):
        return {'status': 'incomplete', 'packets': len(packets), 'missing_timestamps': len(packets)-len(pts)}
    pts.sort()
    deltas = [b-a for a,b in zip(pts, pts[1:])]
    typical = statistics.median(deltas)
    # One timestamp tick is allowed for fractional frame rates in a coarse time base.
    mismatches = sum(d <= 0 or abs(d-typical) > 1 for d in deltas)
    durations = [integer(x.get('duration')) for x in packets]
    invalid_durations = sum(d is not None and (d <= 0 or abs(d-typical) > 1) for d in durations)
    return {'status': 'warn' if mismatches or invalid_durations else 'pass', 'packets': len(packets),
            'median_interval_ticks': typical, 'min_interval_ticks': min(deltas), 'max_interval_ticks': max(deltas),
            'uneven_intervals': mismatches, 'unexpected_packet_durations': invalid_durations,
            'time_base': video.get('time_base'), 'tolerance_ticks': 1}


def local_file(value):
    p = Path(value).expanduser()
    try:
        return p.resolve() if p.is_file() else None
    except OSError:
        return None


def run_checks(args):
    report = {'schema_version': 1, 'tool_version': VERSION, 'profile': args.profile, 'export': None, 'source': None,
              'checks': {'decode': 'not_run', 'cfr': {'status': 'not_requested'}}, 'audio_analysis': [], 'findings': [],
              'limitations': ['Technical checks only; metadata does not prove correct grading, aspect does not prove no stretching/crop, and peak risk does not prove clipped samples.',
                              'No visual, editorial, voice, copyright, platform processing, or device playback assessment.']}
    def add(severity, code, message):
        report['findings'].append({'severity': severity, 'code': code, 'message': message})
    def finish():
        severities = {f['severity'] for f in report['findings']}
        report['status'] = 'FAIL' if 'ERROR' in severities else 'WARN' if 'WARN' in severities else 'PASS'
        return report
    path = local_file(args.file)
    if path is None:
        add('ERROR', 'INPUT_NOT_LOCAL_FILE', 'Export must be an existing local regular file; URLs and pipes are not accepted.')
        return finish()
    if not shutil.which('ffprobe') or not shutil.which('ffmpeg'):
        add('ERROR', 'DEPENDENCY_MISSING', 'ffmpeg and ffprobe must be installed and available on PATH.')
        return finish()
    if args.json_out and Path(args.json_out).expanduser().resolve() == path:
        add('ERROR', 'REPORT_OVERWRITES_INPUT', 'Refusing to overwrite the input media with JSON.')
        return finish()
    try:
        export = report['export'] = probe(path, args.timeout)
    except ToolFailure as e:
        add('ERROR','PROBE_FAILED',str(e)); return finish()
    v = export['video']
    if not v:
        add('ERROR','VIDEO_MISSING','No non-cover-art video stream found.')
    elif not v['width'] or not v['height'] or v['width'] <= 0 or v['height'] <= 0:
        add('ERROR','VIDEO_DIMENSIONS_INVALID','Video width or height is missing/invalid.')
    if export['video_count'] > 1:
        add('WARN','MULTIPLE_VIDEO_STREAMS','Multiple real video streams; orientation and HDR checks use the first, decode checks all.')
    min_sec = args.min_seconds if args.min_seconds is not None else (420 if args.profile == 'long' else None)
    max_sec = args.max_seconds if args.max_seconds is not None else (180 if args.profile == 'short' else 720 if args.profile == 'long' else None)
    orientation = args.orientation if args.orientation else ('vertical' if args.profile == 'short' else 'horizontal' if args.profile == 'long' else 'any')
    d = export['duration_seconds']
    if d is None or d <= 0:
        add('ERROR','DURATION_UNKNOWN','A positive duration could not be established.')
    else:
        if min_sec is not None and d < min_sec:
            add('ERROR','DURATION_TOO_SHORT',f'{d:.3f}s is shorter than the requested {min_sec:g}s minimum.')
        if max_sec is not None and d > max_sec:
            add('ERROR','DURATION_TOO_LONG',f'{d:.3f}s is longer than the requested {max_sec:g}s maximum.')
    if v:
        if orientation != 'any' and v['orientation'] != orientation:
            add('ERROR','ORIENTATION_MISMATCH',f'Expected {orientation}; detected {v["orientation"]} after display rotation and sample aspect ratio.')
        if v['orientation'] == 'unknown':
            add('WARN','DISPLAY_ASPECT_UNKNOWN','Display aspect could not be derived, e.g. non-right-angle rotation.')
        if args.expect_codec and v['codec'] != args.expect_codec:
            add('ERROR','VIDEO_CODEC_MISMATCH',f'Expected codec {args.expect_codec}; detected {v["codec"]}.')
        hdr = v['hdr']; mode = hdr['mode']
        if mode == 'UNKNOWN':
            add('WARN','COLOR_TRANSFER_UNKNOWN','Transfer characteristic is absent or not recognized; do not assume SDR or HDR.')
        if mode in {'HLG','PQ'}:
            if hdr['primaries'] != 'bt2020' or hdr['matrix'] != 'bt2020nc':
                add('WARN','HDR_COLOR_TAGS_INCONSISTENT','HDR transfer is signaled but Rec.2020 primaries/non-constant matrix are missing or different. Review intended mastering format.')
            if hdr['bit_depth'] is None or hdr['bit_depth'] < 10:
                add('WARN','HDR_BIT_DEPTH_RISK','HDR transfer signaled but 10-bit-or-higher depth not established. Review export.')
            if mode == 'PQ' and not any('mastering' in x.lower() for x in hdr['stream_side_data_types']):
                add('WARN','PQ_MASTERING_NOT_SEEN','Mastering display side data not visible in stream-level probe; may exist per-frame or be absent. Review PQ mastering metadata.')
        if args.expect_color != 'any' and mode.lower() != args.expect_color:
            add('ERROR','HDR_EXPECTATION_MISMATCH',f'Expected {args.expect_color.upper()} metadata; detected {mode}.')
        a, n = fraction(v['avg_frame_rate']), fraction(v['nominal_frame_rate'])
        if a and n and abs(float(a-n))/float(n) > .005 and not args.check_cfr:
            add('WARN','FRAME_RATE_METADATA_DIFFERS','Nominal and average frame rates differ by more than 0.5%; may be VFR. Use --check-cfr to inspect packet timestamps.')
    if not export['audio']:
        if args.allow_no_audio:
            add('INFO','AUDIO_ABSENCE_ACK','Audio track absence explicitly allowed.')
        elif args.profile in {'short','long'} or args.require_audio:
            add('ERROR','AUDIO_MISSING','No audio stream found, but the selected policy requires audio.')
        else:
            add('WARN','AUDIO_MISSING','No audio stream found. Confirm the export is intended to be silent.')
    if args.source:
        source = local_file(args.source)
        if source is None:
            add('ERROR','SOURCE_NOT_LOCAL_FILE','Source must be an existing local regular file.')
        elif args.json_out and Path(args.json_out).expanduser().resolve() == source:
            add('ERROR','REPORT_OVERWRITES_INPUT','Refusing to overwrite the source media with JSON.')
        else:
            try:
                src = report['source'] = probe(source,args.timeout)
                sv = src['video']
                if sv and v:
                    sm, em = sv['hdr']['mode'], v['hdr']['mode']
                    if sm != em or sv['hdr']['primaries'] != v['hdr']['primaries'] or sv['hdr']['matrix'] != v['hdr']['matrix']:
                        if args.allow_color_change:
                            add('INFO','SOURCE_COLOR_CHANGE_ACK',f'Source/export color signaling differs ({sm} → {em}); intentional change acknowledged, not validated.')
                        elif sm in {'PQ','HLG'} and em == 'SDR':
                            add('WARN','SOURCE_HDR_TO_SDR',f'Source {sm}, export SDR; possible unwanted conversion or retagging. Review actual image.')
                        else:
                            add('WARN','SOURCE_COLOR_CHANGED',f'Source/export color signaling differs ({sm} → {em}); review conversion and actual image.')
                    if sv['hdr']['dolby_vision_stream_signal'] and not v['hdr']['dolby_vision_stream_signal']:
                        add('WARN','SOURCE_DV_SIGNAL_NOT_RETAINED','Source advertises Dolby Vision side data; export does not. This may be intentional HLG/PQ mastering. Dynamic metadata not inspected.')
                    sr, er = sv['display_aspect_ratio'], v['display_aspect_ratio']
                    if sr and er and abs(er/sr-1) > .02:
                        add('INFO' if args.allow_aspect_change else 'WARN','SOURCE_ASPECT_CHANGE_ACK' if args.allow_aspect_change else 'SOURCE_ASPECT_CHANGED',f'Display ratio changed {sr:.4f} → {er:.4f}; crop, pad, layout or stretch may explain it. Inspect the framing.')
                    if sm == em and sv['hdr']['bit_depth'] and v['hdr']['bit_depth'] and v['hdr']['bit_depth'] < sv['hdr']['bit_depth']:
                        add('WARN','SOURCE_BIT_DEPTH_REDUCED','Source bit depth is higher than export. Review color workflow.')
                else:
                    add('WARN','SOURCE_COMPARE_INCOMPLETE','Source or export has no real video stream to compare.')
            except ToolFailure as e:
                add('ERROR','SOURCE_PROBE_FAILED',str(e))
    if args.metadata_only:
        add('WARN','DECODE_SKIPPED','Metadata-only mode: full media decode was skipped.')
        if export['audio']:
            add('WARN','AUDIO_ANALYSIS_SKIPPED','Metadata-only mode: silence/true peak analysis was skipped.')
        report['checks']['decode'] = 'skipped'
    else:
        try:
            decode(path,args.timeout); report['checks']['decode']='pass'
        except ToolFailure as e:
            report['checks']['decode']='fail';add('ERROR','DECODE_FAILED',str(e))
        for track in export['audio']:
            idx=track['stream_index']
            try:
                result=analyze_audio(path,idx,args.timeout,args.silence_db,args.silence_seconds)
                report['audio_analysis'].append(result)
                if result['status'] != 'pass':
                    add('WARN','AUDIO_ANALYSIS_INCOMPLETE',f'Stream {idx}: no parseable loudness/true-peak summary.')
                if result['silence_intervals']:
                    add('WARN','AUDIO_SILENCE',f'Stream {idx}: {len(result["silence_intervals"])} silence interval(s), {result["silence_total_seconds"]:.2f}s total at ≤ {args.silence_db:g} dB for ≥ {args.silence_seconds:g}s. May be intentional.')
                pk=result['true_peak_dbfs']
                if pk is not None and pk >= args.peak_db:
                    add('WARN','AUDIO_PEAK_RISK',f'Stream {idx}: true-peak estimate {pk:.1f} dBFS meets/exceeds {args.peak_db:g} dBFS threshold. Possible clipping risk; not proof of clipped samples.')
            except ToolFailure as e:
                report['audio_analysis'].append({'stream_index':idx,'status':'incomplete'});add('WARN','AUDIO_ANALYSIS_FAILED',str(e))
    if args.check_cfr and v:
        try:
            result=report['checks']['cfr']=check_cfr(path,v,args.timeout)
            if result['status']!='pass':
                add('WARN','FRAME_TIMING_RISK','Packet presentation intervals are irregular or could not be fully verified. This may be intentional VFR; inspect motion and timing.')
        except ToolFailure as e:
            report['checks']['cfr']={'status':'incomplete'};add('WARN','FRAME_TIMING_INCOMPLETE',str(e))
    return finish()


def human(report):
    e=report['export']; out=[f'ClipCheck {VERSION} | {report["status"]} | profile={report["profile"]}']
    if e:
        out.append(f'{e["filename"]}: duration={e["duration_seconds"]}s | container={e["container"]}')
        v=e['video']
        if v:
            h=v['hdr']; out.append(f'Video: {v["codec"]} {v["width"]}x{v["height"]} ({v["orientation"]}, rotation={v["rotation_degrees"]:g}°) avg fps={v["avg_frame_rate"]}; {h["mode"]} {h["bit_depth"]}-bit {h["primaries"]}/{h["transfer"]}/{h["matrix"]}')
        out.append(f'Audio tracks: {len(e["audio"])}')
        for a in e['audio']:
            out.append(f'  stream {a["stream_index"]}: {a["codec"]}, {a["channels"]} channel(s), {a["sample_rate_hz"]}Hz')
    if report['source']:
        v=report['source']['video']; out.append(f'Source: {report["source"]["filename"]} | '+(f'{v["orientation"]}, {v["hdr"]["mode"]}' if v else 'no video'))
    out.append(f'Full decode: {report["checks"]["decode"]} | CFR packet timing: {report["checks"]["cfr"]["status"]}')
    for a in report['audio_analysis']:
        out.append(f'Audio stream {a["stream_index"]}: {a["status"]}, LUFS={a.get("integrated_lufs")}, true peak={a.get("true_peak_dbfs")} dBFS, silence={a.get("silence_total_seconds")}s')
    for f in report['findings']:
        out.append(f'{f["severity"]} [{f["code"]}] {f["message"]}')
    out.append('Technical preflight only; visual quality, color fidelity, legal rights, and target playback are not validated.')
    return '\n'.join(out)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('file',help='local exported media file');p.add_argument('--source',help='optional local source file, inspected by metadata only')
    p.add_argument('--profile',choices=['generic','short','long'],default='generic',help='generic; short=vertical ≤180s; long=horizontal 420–720s. These are configurable workflow targets, not platform rules.')
    p.add_argument('--orientation',choices=['any','vertical','horizontal','square'],help='override profile orientation')
    p.add_argument('--min-seconds',type=float);p.add_argument('--max-seconds',type=float)
    p.add_argument('--expect-color',choices=['any','sdr','hlg','pq'],default='any');p.add_argument('--expect-codec',help='exact ffprobe video codec name, e.g. h264 or hevc')
    audio=p.add_mutually_exclusive_group();audio.add_argument('--require-audio',action='store_true');audio.add_argument('--allow-no-audio',action='store_true')
    p.add_argument('--allow-color-change',action='store_true',help='record intentional source/export color signaling change');p.add_argument('--allow-aspect-change',action='store_true',help='record intentional source/export display-ratio change')
    p.add_argument('--silence-db',type=float,default=-40);p.add_argument('--silence-seconds',type=float,default=1.5);p.add_argument('--peak-db',type=float,default=-1.0)
    p.add_argument('--check-cfr',action='store_true');p.add_argument('--metadata-only',action='store_true',help='skip full decode and audio analysis; report warns of incomplete checks')
    p.add_argument('--timeout',type=float,default=900,help='timeout in seconds per external subprocess');p.add_argument('--strict',action='store_true',help='exit 1 for warnings, rather than 0')
    p.add_argument('--json',action='store_true',help='JSON report to stdout instead of human output');p.add_argument('--json-out',help='also save JSON report to a new local file; never overwrite existing files')
    p.add_argument('--version',action='version',version=VERSION)
    args=p.parse_args(argv)
    for key in ('min_seconds','max_seconds','silence_db','silence_seconds','peak_db','timeout'):
        val=getattr(args,key)
        if val is not None and not math.isfinite(val):p.error(f'--{key.replace("_","-")} must be finite')
    if args.timeout<=0 or args.silence_seconds<=0 or args.silence_db>0:
        p.error('timeout and silence-seconds must be positive; silence-db must be <=0')
    if any(v is not None and v<0 for v in (args.min_seconds,args.max_seconds)) or (args.min_seconds is not None and args.max_seconds is not None and args.min_seconds>args.max_seconds):
        p.error('duration bounds must be nonnegative and minimum <= maximum')
    report=run_checks(args)
    if args.json_out and not any(f['code']=='REPORT_OVERWRITES_INPUT' for f in report['findings']):
        try:
            with Path(args.json_out).expanduser().open('x',encoding='utf-8') as fp:
                json.dump(report,fp,ensure_ascii=False,indent=2,allow_nan=False);fp.write('\n')
        except OSError:
            report['findings'].append({'severity':'ERROR','code':'REPORT_WRITE_FAILED','message':'Could not create requested JSON report (existing files are not overwritten).'});report['status']='FAIL'
    print(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False) if args.json else human(report))
    return 2 if report['status']=='FAIL' else 1 if report['status']=='WARN' and args.strict else 0

if __name__=='__main__':sys.exit(main())
