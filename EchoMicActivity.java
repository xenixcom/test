package io.ionic.echo;
import android.app.Activity;
import android.os.Bundle;
import android.media.AudioRecord;
import android.media.AudioFormat;
import android.media.MediaRecorder;
import android.util.Log;
import android.widget.TextView;
import java.io.*;
public class MainActivity extends Activity {
  @Override public void onCreate(Bundle b) {
    super.onCreate(b);
    TextView t=new TextView(this); t.setText("Echo synthetic microphone probe"); setContentView(t);
    new Thread(() -> {
      AudioRecord ar=null;
      try {
        int rate=48000, total=rate*6;
        int min=AudioRecord.getMinBufferSize(rate,AudioFormat.CHANNEL_IN_MONO,AudioFormat.ENCODING_PCM_16BIT);
        if(min<=0) throw new IOException("min buffer "+min);
        ar=new AudioRecord(MediaRecorder.AudioSource.MIC,rate,AudioFormat.CHANNEL_IN_MONO,AudioFormat.ENCODING_PCM_16BIT,Math.max(min*2,8192));
        if(ar.getState()!=AudioRecord.STATE_INITIALIZED) throw new IOException("not initialized");
        ar.startRecording();
        short[] buf=new short[2048];
        try(FileOutputStream out=openFileOutput("probe.raw",MODE_PRIVATE)) {
          int n=0;
          while(n<total) {
            int k=ar.read(buf,0,Math.min(buf.length,total-n));
            if(k<=0) throw new IOException("read "+k);
            for(int i=0;i<k;i++){out.write(buf[i]&255);out.write((buf[i]>>8)&255);}
            n+=k;
          }
        }
        ar.stop();
        try(FileOutputStream done=openFileOutput("probe.done",MODE_PRIVATE)){done.write("OK".getBytes());}
        Log.i("EchoMic","record complete");
      } catch(Exception e) {
        Log.e("EchoMic","record failed",e);
        try(FileOutputStream done=openFileOutput("probe.done",MODE_PRIVATE)){done.write(("ERROR "+e).getBytes());}catch(Exception ignored){}
      } finally {if(ar!=null)ar.release();}
    }).start();
  }
}
