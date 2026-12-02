package io.ionic.echo;
import android.app.Activity;
import android.os.Bundle;
import android.os.SystemClock;
import android.os.Process;
import android.media.AudioRecord;
import android.media.AudioFormat;
import android.media.MediaRecorder;
import android.util.Log;
import android.widget.TextView;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.UUID;
import org.json.JSONObject;

public class MainActivity extends Activity {
  private final String instance=UUID.randomUUID().toString();
  private void atomic(String name,String value) throws Exception {
    File tmp=new File(getFilesDir(),name+".tmp");
    try(FileOutputStream out=new FileOutputStream(tmp)){
      out.write(value.getBytes(StandardCharsets.UTF_8));out.flush();
    }
    if(!tmp.renameTo(new File(getFilesDir(),name)))throw new IOException("rename "+name);
  }
  private JSONObject identity(String id) throws Exception {
    return new JSONObject().put("id",id).put("pid",Process.myPid()).put("instance",instance);
  }
  @Override public void onCreate(Bundle b){
    super.onCreate(b);
    TextView t=new TextView(this);t.setText("Echo V22 lifecycle probe");setContentView(t);
    new Thread(()->{
      try{
        atomic("v22-ready.json",identity("ready").toString());
        for(int cycle=1;cycle<=60;cycle++){
          String id=String.format(java.util.Locale.ROOT,"cycle-%02d",cycle);
          File request=new File(getFilesDir(),id+".start");
          long deadline=SystemClock.elapsedRealtime()+120000;
          while(!request.isFile() && SystemClock.elapsedRealtime()<deadline)Thread.sleep(100);
          if(!request.isFile())throw new IOException("start timeout "+id);
          if(!request.delete())throw new IOException("consume start "+id);
          int[] rates={16000,44100,44100,48000,48000};
          int[] channels={1,1,2,1,2};
          int pair=(cycle-1)/2;
          int index=(pair%15)/3;
          int warmMs=((cycle-1)%2 == ((pair/15)%2)) ? 250 : 500;
          try {capture(id,rates[index],channels[index],warmMs);}
          catch(Exception e){
            atomic(id+".done.json",identity(id).put("error",e.toString()).put("requested_rate",rates[index]).put("requested_channels",channels[index]).toString());
            Log.e("EchoV22",id,e);
          }
        }
        atomic("v22-finished.json",identity("finished").toString());
      }catch(Exception e){
        Log.e("EchoV22","lifecycle failed",e);
        try{atomic("v22-error.json",identity("error").put("error",e.toString()).toString());}catch(Exception ignored){}
      }
    },"echo-v22").start();
  }
  private void capture(String id,int rate,int channels,int warmMs) throws Exception {
    final int total=rate*channels*6;
    final int mask=channels==1?AudioFormat.CHANNEL_IN_MONO:AudioFormat.CHANNEL_IN_STEREO;
    int actualRate=0,actualChannels=0,actualEncoding=0;
    AudioRecord ar=null;
    long begin=0,end=0,startCall=0,stopCall=0,recordBegin=0;
    int warmSamples=0;int n=0,reads=0,min=0,buffer=0;
    try{
      min=AudioRecord.getMinBufferSize(rate,mask,AudioFormat.ENCODING_PCM_16BIT);
      if(min<=0)throw new IOException("min buffer "+min);
      ar=new AudioRecord(MediaRecorder.AudioSource.MIC,rate,mask,AudioFormat.ENCODING_PCM_16BIT,Math.max(min*2,8192));
      if(ar.getState()!=AudioRecord.STATE_INITIALIZED)throw new IOException("not initialized");
      buffer=ar.getBufferSizeInFrames();
      actualRate=ar.getSampleRate();actualChannels=ar.getChannelCount();actualEncoding=ar.getAudioFormat();
      if(actualRate!=rate || actualChannels!=channels || actualEncoding!=AudioFormat.ENCODING_PCM_16BIT)
        throw new IOException("unexpected actual format "+actualRate+"/"+actualChannels+"/"+actualEncoding);
      long t=SystemClock.elapsedRealtimeNanos();
      ar.startRecording();begin=SystemClock.elapsedRealtimeNanos();startCall=begin-t;
      if(ar.getRecordingState()!=AudioRecord.RECORDSTATE_RECORDING)throw new IOException("not recording");
      atomic(id+".recording.json",identity(id).put("start_ns",begin).toString());
      short[] buf=new short[2048];byte[] bytes=new byte[4096];
      // Drain a fixed number of startup frames; preserve them separately.
      // No stop/restart or sleeping in place of reading.
      int warmTarget=rate*warmMs/1000*channels;
      if(warmTarget>0){
        try(FileOutputStream warm=openFileOutput(id+"-warm.raw",MODE_PRIVATE)){
          while(warmSamples<warmTarget){
            int k=ar.read(buf,0,Math.min(buf.length,warmTarget-warmSamples));
            if(k<=0 || k%channels!=0)throw new IOException("warm read "+k);
            for(int i=0;i<k;i++){bytes[2*i]=(byte)buf[i];bytes[2*i+1]=(byte)(buf[i]>>8);}
            warm.write(bytes,0,k*2);warmSamples+=k;
            if(SystemClock.elapsedRealtimeNanos()-begin>5000000000L)throw new IOException("warm deadline");
          }
        }
      }
      recordBegin=SystemClock.elapsedRealtimeNanos();
      try(FileOutputStream out=openFileOutput(id+".raw",MODE_PRIVATE)){
        while(n<total){
          int k=ar.read(buf,0,Math.min(buf.length,total-n));
          if(k<=0 || k%channels!=0)throw new IOException("read "+k);
          for(int i=0;i<k;i++){bytes[2*i]=(byte)buf[i];bytes[2*i+1]=(byte)(buf[i]>>8);}
          out.write(bytes,0,k*2);n+=k;reads++;
          if(SystemClock.elapsedRealtimeNanos()-begin>20000000000L)throw new IOException("capture deadline");
        }
      }
      t=SystemClock.elapsedRealtimeNanos();ar.stop();end=SystemClock.elapsedRealtimeNanos();stopCall=end-t;
      if(ar.getRecordingState()!=AudioRecord.RECORDSTATE_STOPPED)throw new IOException("not stopped");
    }finally{if(ar!=null)ar.release();}
    JSONObject result=identity(id).put("samples",n).put("reads",reads).put("rate",actualRate).put("channels",actualChannels).put("encoding",actualEncoding)
      .put("requested_rate",rate).put("requested_channels",channels).put("frames",n/channels)
      .put("min_buffer_bytes",min).put("buffer_frames",buffer)
      .put("start_ns",begin).put("stop_ns",end).put("duration_ns",end-recordBegin)
      .put("record_begin_ns",recordBegin).put("warm_ms",warmMs).put("warm_samples",warmSamples).put("warm_duration_ns",recordBegin-begin)
      .put("start_call_ns",startCall).put("stop_call_ns",stopCall).put("released",true);
    atomic(id+".done.json",result.toString());
    Log.i("EchoV22",result.toString());
  }
}
