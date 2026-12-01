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
    TextView t=new TextView(this);t.setText("Echo V20 lifecycle probe");setContentView(t);
    new Thread(()->{
      try{
        atomic("v20-ready.json",identity("ready").toString());
        for(int cycle=1;cycle<=10;cycle++){
          String id=String.format(java.util.Locale.ROOT,"cycle-%02d",cycle);
          File request=new File(getFilesDir(),id+".start");
          long deadline=SystemClock.elapsedRealtime()+120000;
          while(!request.isFile() && SystemClock.elapsedRealtime()<deadline)Thread.sleep(100);
          if(!request.isFile())throw new IOException("start timeout "+id);
          if(!request.delete())throw new IOException("consume start "+id);
          capture(id);
        }
        atomic("v20-finished.json",identity("finished").toString());
      }catch(Exception e){
        Log.e("EchoV20","lifecycle failed",e);
        try{atomic("v20-error.json",identity("error").put("error",e.toString()).toString());}catch(Exception ignored){}
      }
    },"echo-v20").start();
  }
  private void capture(String id) throws Exception {
    final int rate=48000,total=rate*6;
    AudioRecord ar=null;
    long begin=0,end=0,startCall=0,stopCall=0;int n=0,reads=0,min=0,buffer=0;
    try{
      min=AudioRecord.getMinBufferSize(rate,AudioFormat.CHANNEL_IN_MONO,AudioFormat.ENCODING_PCM_16BIT);
      if(min<=0)throw new IOException("min buffer "+min);
      ar=new AudioRecord(MediaRecorder.AudioSource.MIC,rate,AudioFormat.CHANNEL_IN_MONO,AudioFormat.ENCODING_PCM_16BIT,Math.max(min*2,8192));
      if(ar.getState()!=AudioRecord.STATE_INITIALIZED)throw new IOException("not initialized");
      buffer=ar.getBufferSizeInFrames();
      long t=SystemClock.elapsedRealtimeNanos();
      ar.startRecording();begin=SystemClock.elapsedRealtimeNanos();startCall=begin-t;
      if(ar.getRecordingState()!=AudioRecord.RECORDSTATE_RECORDING)throw new IOException("not recording");
      atomic(id+".recording.json",identity(id).put("start_ns",begin).toString());
      short[] buf=new short[2048];byte[] bytes=new byte[4096];
      try(FileOutputStream out=openFileOutput(id+".raw",MODE_PRIVATE)){
        while(n<total){
          int k=ar.read(buf,0,Math.min(buf.length,total-n));
          if(k<=0)throw new IOException("read "+k);
          for(int i=0;i<k;i++){bytes[2*i]=(byte)buf[i];bytes[2*i+1]=(byte)(buf[i]>>8);}
          out.write(bytes,0,k*2);n+=k;reads++;
          if(SystemClock.elapsedRealtimeNanos()-begin>20000000000L)throw new IOException("capture deadline");
        }
      }
      t=SystemClock.elapsedRealtimeNanos();ar.stop();end=SystemClock.elapsedRealtimeNanos();stopCall=end-t;
      if(ar.getRecordingState()!=AudioRecord.RECORDSTATE_STOPPED)throw new IOException("not stopped");
    }finally{if(ar!=null)ar.release();}
    JSONObject result=identity(id).put("samples",n).put("reads",reads).put("rate",rate)
      .put("min_buffer_bytes",min).put("buffer_frames",buffer)
      .put("start_ns",begin).put("stop_ns",end).put("duration_ns",end-begin)
      .put("start_call_ns",startCall).put("stop_call_ns",stopCall).put("released",true);
    atomic(id+".done.json",result.toString());
    Log.i("EchoV20",result.toString());
  }
}
