import { execFileSync } from 'node:child_process';

/** Generate a self-contained VFR clip with known speech and acoustic regions. */
export function makePilotClip(filePath: string, tag: string): void {
  const speech = "flite=text='Hello world. This is a test of video annotation.':voice=slt";
  execFileSync('ffmpeg', [
    '-nostdin', '-v', 'error',
    '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=20:duration=8',
    '-f', 'lavfi', '-i', 'anullsrc=r=16000:cl=mono:d=2',
    '-f', 'lavfi', '-i', `${speech},aresample=16000,apad,atrim=duration=4`,
    '-f', 'lavfi', '-i', 'sine=frequency=660:sample_rate=16000:duration=2,volume=3',
    // Keep every second frame for the first four seconds, then keep every frame.
    '-filter_complex', "[0:v]select='if(lt(t,4),not(mod(n,2)),1)'[video];[1:a][2:a][3:a]concat=n=3:v=0:a=1[audio]",
    '-map', '[video]', '-map', '[audio]', '-fps_mode', 'vfr', '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
    '-c:a', 'aac', '-ar', '16000', '-metadata', `comment=${tag}`, '-movflags', '+faststart', filePath,
  ], { timeout: 30_000 });
}
