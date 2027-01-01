"""Integration tests use only synthetic, locally produced fixtures."""
import json, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
CLI=Path(__file__).resolve().parents[1]/'clipcheck.py'

def make(path, size='160x288', audio='sine=frequency=997:sample_rate=48000', color='sdr', duration=2, video_codec=None):
    p=Path(path); cmd=['ffmpeg','-hide_banner','-loglevel','error','-y','-threads','1','-f','lavfi','-i',f'testsrc2=size={size}:rate=25']
    if audio is not None: cmd += ['-f','lavfi','-i',audio]
    cmd+=['-t',str(duration),'-c:v',video_codec or ('libx264' if color=='sdr' else 'libx265'),'-preset','ultrafast','-threads','1']
    if color=='sdr':cmd+=['-vf','setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709','-pix_fmt','yuv420p','-x264-params','colorprim=bt709:transfer=bt709:colormatrix=bt709','-colorspace','bt709','-color_primaries','bt709','-color_trc','bt709','-color_range','tv']
    else:
        trc='arib-std-b67' if color=='hlg' else 'smpte2084'
        cmd+=['-vf',f'setparams=range=limited:color_primaries=bt2020:color_trc={trc}:colorspace=bt2020nc','-pix_fmt','yuv420p10le','-x265-params',f'pools=none:frame-threads=1:log-level=error:colorprim=bt2020:transfer={trc}:colormatrix=bt2020nc','-colorspace','bt2020nc','-color_primaries','bt2020','-color_trc',trc,'-color_range','tv']
    if audio is not None: cmd+=['-c:a','pcm_s16le' if p.suffix=='.mkv' else 'aac']
    else:cmd+=['-an']
    if p.suffix=='.mp4':cmd+=['-movflags','+faststart']
    subprocess.run(cmd+[str(p)],check=True,capture_output=True,timeout=60)

@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'ffmpeg and ffprobe required')
class CLITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory(); cls.root=Path(cls.tmp.name)
        make(cls.root/'good vertical.mp4'); make(cls.root/'horizontal.mp4',size='288x160');make(cls.root/'no_audio.mp4',audio=None)
        make(cls.root/'silent.mp4',audio='anullsrc=r=48000:cl=mono',duration=3)
        make(cls.root/'clipped.mkv',audio='aevalsrc=1:s=48000',duration=2)
        make(cls.root/'hlg.mp4',size='288x160',color='hlg');make(cls.root/'pq.mp4',size='288x160',color='pq')
        make(cls.root/'mixedhdr.mp4',size='288x160',color='hlg',duration=2)
        # Rotation is stored as a display matrix, not a physical transposition.
        subprocess.run(['ffmpeg','-v','error','-y','-display_rotation:v:0','90','-i',str(cls.root/'horizontal.mp4'),'-c','copy',str(cls.root/'rotated.mp4')],check=True,capture_output=True)
        data=(cls.root/'good vertical.mp4').read_bytes();(cls.root/'truncated.mp4').write_bytes(data[:int(len(data)*.65)])
        (cls.root/'invalid.mp4').write_bytes(b'not a video')
    @classmethod
    def tearDownClass(cls): cls.tmp.cleanup()
    def run_cli(self,*args,code=0):
        p=subprocess.run([sys.executable,str(CLI),*map(str,args),'--json'],capture_output=True,text=True,timeout=90)
        self.assertEqual(p.returncode,code,p.stdout+'\n'+p.stderr); return json.loads(p.stdout)
    def codes(self,r):return {x['code'] for x in r['findings']}
    def test_good_vertical(self):
        r=self.run_cli(self.root/'good vertical.mp4','--profile','short','--check-cfr')
        self.assertEqual(r['status'],'PASS'); self.assertEqual(r['export']['video']['orientation'],'vertical'); self.assertEqual(r['export']['video']['hdr']['mode'],'SDR');self.assertEqual(r['checks']['decode'],'pass');self.assertEqual(r['checks']['cfr']['status'],'pass');self.assertGreater(r['audio_analysis'][0]['true_peak_dbfs'],-40)
    def test_profile_wrong_orientation(self):
        r=self.run_cli(self.root/'horizontal.mp4','--profile','short',code=2);self.assertIn('ORIENTATION_MISMATCH',self.codes(r))
    def test_rotation(self):
        r=self.run_cli(self.root/'rotated.mp4','--profile','short');self.assertEqual(r['export']['video']['orientation'],'vertical');self.assertEqual(abs(r['export']['video']['rotation_degrees']),90)
    def test_duration(self):
        r=self.run_cli(self.root/'good vertical.mp4','--min-seconds','4',code=2);self.assertIn('DURATION_TOO_SHORT',self.codes(r))
    def test_no_audio(self):
        r=self.run_cli(self.root/'no_audio.mp4','--profile','short',code=2);self.assertIn('AUDIO_MISSING',self.codes(r))
        r=self.run_cli(self.root/'no_audio.mp4','--profile','short','--allow-no-audio');self.assertNotIn('AUDIO_MISSING',self.codes(r))
    def test_silence(self):
        r=self.run_cli(self.root/'silent.mp4','--strict',code=1);self.assertIn('AUDIO_SILENCE',self.codes(r));self.assertGreater(r['audio_analysis'][0]['silence_total_seconds'],2.5)
    def test_clipping_risk(self):
        r=self.run_cli(self.root/'clipped.mkv','--strict',code=1);self.assertIn('AUDIO_PEAK_RISK',self.codes(r));self.assertGreaterEqual(r['audio_analysis'][0]['true_peak_dbfs'],-.1)
    def test_hdr_modes(self):
        r=self.run_cli(self.root/'hlg.mp4','--expect-color','hlg');self.assertEqual(r['export']['video']['hdr']['mode'],'HLG');self.assertEqual(r['export']['video']['hdr']['bit_depth'],10)
        r=self.run_cli(self.root/'pq.mp4','--expect-color','pq');self.assertEqual(r['export']['video']['hdr']['mode'],'PQ');self.assertEqual(r['export']['video']['hdr']['bit_depth'],10)
    def test_source_compare(self):
        r=self.run_cli(self.root/'good vertical.mp4','--source',self.root/'hlg.mp4','--strict',code=1);self.assertIn('SOURCE_HDR_TO_SDR',self.codes(r));self.assertIn('SOURCE_ASPECT_CHANGED',self.codes(r))
        r=self.run_cli(self.root/'good vertical.mp4','--source',self.root/'hlg.mp4','--allow-color-change','--allow-aspect-change');self.assertNotIn('SOURCE_HDR_TO_SDR',self.codes(r));self.assertNotIn('SOURCE_ASPECT_CHANGED',self.codes(r));self.assertIn('SOURCE_COLOR_CHANGE_ACK',self.codes(r))
    def test_expect_hdr_not_sdr(self):
        r=self.run_cli(self.root/'horizontal.mp4','--expect-color','hlg',code=2);self.assertIn('HDR_EXPECTATION_MISMATCH',self.codes(r))
    def test_truncated(self):
        r=self.run_cli(self.root/'truncated.mp4',code=2);self.assertTrue({'DECODE_FAILED','PROBE_FAILED'} & self.codes(r))
    def test_invalid_file(self):
        r=self.run_cli(self.root/'invalid.mp4',code=2);self.assertIn('PROBE_FAILED',self.codes(r))
    def test_json_out_and_human(self):
        out=self.root/'report.json';p=subprocess.run([sys.executable,str(CLI),str(self.root/'good vertical.mp4'),'--json-out',str(out)],capture_output=True,text=True,timeout=90)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('PASS',p.stdout);self.assertEqual(json.loads(out.read_text())['status'],'PASS')
    def test_metadata_only_is_incomplete(self):
        r=self.run_cli(self.root/'good vertical.mp4','--metadata-only','--strict',code=1);self.assertEqual(r['checks']['decode'],'skipped');self.assertIn('DECODE_SKIPPED',self.codes(r));self.assertIn('AUDIO_ANALYSIS_SKIPPED',self.codes(r))
    def test_report_never_overwrites_input(self):
        p=self.root/'good vertical.mp4'; before=p.read_bytes();r=self.run_cli(p,'--json-out',p,code=2);self.assertIn('REPORT_OVERWRITES_INPUT',self.codes(r));self.assertEqual(p.read_bytes(),before)
    def test_existing_report_not_overwritten(self):
        out=self.root/'existing.json';out.write_text('leave me alone');r=self.run_cli(self.root/'good vertical.mp4','--json-out',out,code=2);self.assertIn('REPORT_WRITE_FAILED',self.codes(r));self.assertEqual(out.read_text(),'leave me alone')
    def test_square_and_expected_codec(self):
        p=self.root/'square.mp4';make(p,size='160x160');r=self.run_cli(p,'--orientation','square','--expect-codec','h264');self.assertEqual(r['export']['video']['orientation'],'square');r=self.run_cli(p,'--expect-codec','hevc',code=2);self.assertIn('VIDEO_CODEC_MISMATCH',self.codes(r))
    def test_packet_timing_warning(self):
        p=self.root/'vfr.mp4';subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y','-f','lavfi','-i','testsrc2=size=160x288:rate=25','-t','2','-vf',"select='not(mod(n,3))+not(mod(n,5))',setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709",'-fps_mode','vfr','-c:v','libx264','-preset','ultrafast','-threads','1','-x264-params','colorprim=bt709:transfer=bt709:colormatrix=bt709',str(p)],check=True,capture_output=True,timeout=60)
        r=self.run_cli(p,'--check-cfr','--allow-no-audio','--strict',code=1);self.assertIn('FRAME_TIMING_RISK',self.codes(r));self.assertGreater(r['checks']['cfr']['uneven_intervals'],0)
    def test_nonlocal(self):
        p=subprocess.run([sys.executable,str(CLI),'https://example.com/out.mp4','--json'],capture_output=True,text=True,timeout=10);self.assertEqual(p.returncode,2);self.assertIn('INPUT_NOT_LOCAL_FILE',{x['code'] for x in json.loads(p.stdout)['findings']})

if __name__=='__main__':unittest.main()
