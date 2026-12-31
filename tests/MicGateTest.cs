// In-memory mic controls and synthetic PCM only. No devices or live UI.
using System;
using System.IO;
using System.Linq;
using NAudio.Wave;

namespace MeetingAI
{
    internal static class MicGateTest
    {
        const long MS=10000, BaseTime=200000000;
        static int State(MicGate gate,int t)
        {
            long confirmed,epoch;
            return gate.Read(BaseTime+t*MS,out confirmed,out epoch);
        }
        static void Signal(MicGate gate,int at,int raw)
        {
            gate.Observe(raw,BaseTime+at*MS,BaseTime+(at+2)*MS,gate.Revision);
        }
        static void Assert(bool ok,string description)
        {
            if(!ok)throw new InvalidDataException(description);
        }
        static void CheckState()
        {
            var gate=new MicGate();
            Assert(State(gate,0)==0,"denied at startup");
            Signal(gate,10,1);Assert(State(gate,12)==0,"one confirmation insufficient");
            Signal(gate,105,1);Assert(State(gate,107)==1,"second confirmation opens");
            long old=gate.Revision;
            gate.Invalidate();
            gate.Observe(1,BaseTime+110*MS,BaseTime+125*MS,old);
            Assert(State(gate,130)==0,"old positive after mute rejected");
            Signal(gate,170,-1);Assert(State(gate,172)==-1,"Zoom mute");
            Signal(gate,280,1);Signal(gate,380,1);
            Assert(State(gate,385)==1 && State(gate,785)==0,"expires if stuck");
            gate.Observe(1,BaseTime+800*MS,BaseTime+1250*MS,gate.Revision);
            Assert(State(gate,1255)==0,"late positive is not fresh");
            gate.Hold(true);Signal(gate,1300,1);Signal(gate,1400,1);
            Assert(State(gate,1410)==-2,"manual block takes precedence");
            gate.Hold(false);Signal(gate,1500,1);
            Assert(State(gate,1510)==0,"release never forces unmute");
            Signal(gate,1600,1);Assert(State(gate,1610)==1,"fresh confirmation after release");
            Signal(gate,1700,0);Assert(State(gate,1710)==0,"unknown stops immediately");
            var visual=new MicGate(true);
            Signal(visual,10,1);Signal(visual,1010,1);
            Assert(State(visual,2200)==1,"sparse normal frame refresh");
            Assert(State(visual,2411)==0,"stale toolbar closes");
            Signal(visual,3100,1);Signal(visual,3250,-1);
            Assert(State(visual,3260)==-1,"visually confirmed mute");
            Console.WriteLine("Startup, stale, late, invalidation, hold and release passed");
        }

        static short[] Read(string dir,string kind)
        {
            return Directory.GetFiles(dir,"*."+kind+".wav").OrderBy(p=>p).SelectMany(file=>{
                using(var reader=new WaveFileReader(file)){
                    var samples=new short[reader.Length/2];
                    var bytes=new byte[reader.Length];
                    Assert(reader.Read(bytes,0,bytes.Length)==bytes.Length,"wav length");
                    Buffer.BlockCopy(bytes,0,samples,0,bytes.Length);
                    return samples;
                }
            }).ToArray();
        }

        static void Simulate(string path)
        {
            var gate=new MicGate();
            var sink=new Capture.Chunks(path,true);
            var privacy=new Capture.MicTimeline(gate,sink,BaseTime);
            var pcm=Enumerable.Repeat(.125f,160).ToArray();
            var dir=Path.Combine(path,"audio");
            int t;
            for(t=0;t<65500;t+=10){
                // Mute, unknown, stalled UI, manual hold, mute spanning a WAV
                // boundary, rapid mute/re-open, lost provider across second split.
                if(t==12000)gate.Hold(true);
                if(t==14000)gate.Hold(false);
                if(t%100==0 && !(t>=8000 && t<9800)){
                    int raw=t<1000 || (t>=3000 && t<4200) || (t>=30200 && t<32000) ||
                        (t>=60100 && t<62500)?-1:(t>=5400 && t<6500)?0:1;
                    Signal(gate,t,raw);
                }
                if(t==41000){
                    gate.Invalidate();
                    Signal(gate,t,1); Signal(gate,t+1,1);
                }
                bool alive=t<64400;
                int status=privacy.Tick(BaseTime+(t+5)*MS,alive,true);
                Assert(privacy.Open==(status==1),"gate state");
                sink.Write(false,t*16,pcm,pcm.Length);
                if(privacy.Open)sink.Write(true,t*16,pcm,pcm.Length);
                sink.Flush((t+10)*MS,false);
                if(t==30100)Assert(!File.Exists(Path.Combine(dir,"000000.ready")),"no early ASR");
            }
            privacy.Finish();
            sink.Flush(t*MS,true);
            Assert(!String.IsNullOrEmpty(privacy.Warning),"missing unknown warning");
            var mic=Read(dir,"mic");
            var meeting=Read(dir,"out");
            Assert(mic.Length==65500*16 && meeting.Length==mic.Length,"continuous audio clock");
            Assert(meeting.All(sample=>sample>0),"meeting track unaffected by mic suppression");
            Action<int,int,bool> verify=(begin,end,positive)=>{
                for(int i=begin*16;i<end*16;i++)
                    Assert((mic[i]!=0)==positive,"unexpected microphone sample near "+i/16+" ms");
            };
            verify(0,1100,false);
            verify(1150,2450,true);
            verify(2700,4300,false);
            verify(4400,4900,true);
            verify(5100,6600,false);
            verify(6800,7450,true);
            verify(7650,9900,false);
            verify(10000,11400,true);
            verify(11700,14100,false);
            verify(14200,29700,true);
            verify(29800,32100,false);
            verify(32200,40400,true);
            verify(40700,41010,false);
            verify(41050,59400,true);
            verify(59700,62600,false);
            verify(62700,63800,true);
            verify(64000,65500,false);
            Console.WriteLine("65.5s PCM / 3 WAV pairs: muted and unknown spans empty, conference continuous.");
        }
        static void SparseToolbar(string path)
        {
            var gate=new MicGate(true);
            var sink=new Capture.Chunks(path,true,false,true);
            var policy=new Capture.MicTimeline(gate,sink,BaseTime);
            var pcm=Enumerable.Repeat(.125f,160).ToArray();
            for(int t=0;t<36500;t+=10){
                // A single frame per second, then a capture stall crossing
                // the 30 s WAV boundary, followed by a new mic permission.
                if(t==27000 || t==28000 || t==29000 || t==32000 ||
                   t==33000 || t==34000)Signal(gate,t,1);
                if(t==34900)Signal(gate,t,-1);
                if(t==35400)gate.Invalidate();
                policy.Tick(BaseTime+(t+3)*MS,true,true);
                sink.Write(false,t*16,pcm,pcm.Length);
                if(policy.Open)sink.Write(true,t*16,pcm,pcm.Length);
                sink.Flush((t+10)*MS,false);
                if(t==31000)Assert(!File.Exists(Path.Combine(path,"audio","000000.ready")),"toolbar tail published too early");
            }
            policy.Finish();
            sink.Flush(36500*MS,true);
            var mic=Read(Path.Combine(path,"audio"),"mic");
            var meeting=Read(Path.Combine(path,"audio"),"out");
            Assert(mic.Length==36500*16 && meeting.Length==mic.Length && meeting.All(x=>x!=0),"toolbar meeting continuity");
            for(int n=0;n<mic.Length;n++){
                bool approved=(n>=28000*16 && n<28650*16) || (n>=33000*16 && n<33650*16);
                Assert((mic[n]!=0)==approved,"toolbar stale or muted samples retained");
            }
            Console.WriteLine("1 fps toolbar, lost frames over WAV boundary, recovery and re-mute passed");
        }

        static void EndWhileOpen(string path)
        {
            var gate=new MicGate();
            var sink=new Capture.Chunks(path,true);
            var privacy=new Capture.MicTimeline(gate,sink,BaseTime);
            var pcm=Enumerable.Repeat(.25f,1600).ToArray();
            for(int t=0;t<2000;t+=100){
                Signal(gate,t,1);
                if(privacy.Tick(BaseTime+(t+3)*MS,true,true)==1)sink.Write(true,t*16,pcm,pcm.Length);
            }
            privacy.Finish(); // failure before the next positive or mute arrives
            sink.Flush(2000*MS,true);
            var mic=Read(Path.Combine(path,"audio"),"mic");
            Assert(mic.Skip(1550*16).All(x=>x==0) && mic[1500*16]!=0,"unconfirmed last tail");
            Console.WriteLine("Unconfirmed shutdown tail discarded.");
        }
        static void ManualAndRoom(string path,bool manual)
        {
            var gate=new MicGate();
            if(manual)gate.Hold(true);
            var sink=new Capture.Chunks(path,true,!manual);
            var policy=new Capture.MicTimeline(gate,sink,BaseTime,false,manual?"Teams":"现场讨论");
            var pcm=Enumerable.Repeat(.125f,160).ToArray();
            for(int t=0;t<3600;t+=10){
                if(manual && t==600)gate.Hold(false);
                if(t==1600)gate.Hold(true);
                if(t==2400)gate.Hold(false);
                bool connected=!manual || t<3300;
                int state=policy.Tick(BaseTime+t*MS,connected,true);
                bool expected=connected && (!manual || t>=600) && (t<1600 || t>=2400);
                Assert((state==1)==expected && policy.Open==expected,"manual input state t="+t+" manual="+manual);
                if(expected)sink.Write(true,t*16,pcm,pcm.Length);
                sink.Flush((t+10)*MS,false);
            }
            policy.Tick(BaseTime+3600*MS,!manual,false);
            policy.Finish();
            sink.Flush(3600*MS,true);
            var mic=Read(Path.Combine(path,"audio"),"mic");
            Assert(policy.Warning=="","No false warning for intentionally unsynced mic");
            Assert(mic.Length==3600*16 && (mic[300*16]!=0)==!manual,"manual starts muted, room starts recording");
            Assert(mic[900*16]!=0 && mic[2650*16]!=0,"record and resume");
            Assert(mic.Skip(1300*16).Take(1100*16).All(x=>x==0),"no retained paused or uncertain audio");
            Assert((mic.Last()!=0)==!manual,"room finishes, disconnected manual stops");
            if(!manual)Assert(Directory.GetFiles(Path.Combine(path,"audio"),"*.out.wav").Length==0,"no room playback track");
        }
        static void CheckSources()
        {
            foreach(var app in new[]{"zoom","teams","tencent","feishu"}){
                using(var c=new Capture(null,null,null,null,true,null,app,true))
                    Assert(c.MicHeld,"manual must begin held");
                using(var c=new Capture(null,null,null,null,true,null,app))
                    Assert(!c.MicHeld && c.MicrophoneState==0,"sync begins unconfirmed");
                try{
                    using(var c=new Capture(null,null,null,null,false,null,app)){}
                    throw new Exception("Accepted app as global playback device");
                }catch(ArgumentException){}
            }
            using(var c=new Capture(null,null,null,null,false,null,"room")){
                c.HoldMic(true);Assert(c.MicHeld,"room hold");
                c.HoldMic(false);Assert(!c.MicHeld,"room release");
            }
            try{
                using(var c=new Capture(null,null,null,null,true,null,"room")){}
                throw new Exception("Accepted app loopback for room");
            }catch(ArgumentException){}
        }
        static int Main(string[] args)
        {
            try{
                if(args.Length!=1 || Directory.Exists(args[0]))return 2;
                CheckState();
                CheckSources();
                ManualAndRoom(Path.Combine(args[0],"manual"),true);
                ManualAndRoom(Path.Combine(args[0],"room"),false);
                Console.WriteLine("Room, app manual mode, pause, recovery and source restrictions passed");
                SparseToolbar(Path.Combine(args[0],"toolbar"));
                Simulate(args[0]);
                EndWhileOpen(Path.Combine(args[0],"short"));
                return 0;
            }catch(Exception ex){Console.Error.WriteLine(ex);return 1;}
        }
    }
}
