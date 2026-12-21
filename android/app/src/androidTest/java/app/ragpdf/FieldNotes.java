package app.ragpdf;

import android.content.Context;
import android.database.sqlite.SQLiteDatabase;
import android.graphics.*;
import android.graphics.pdf.PdfDocument;
import android.net.Uri;
import android.widget.TextView;
import java.io.*;

/** Synthetic visual QA only. These files and the answer fixture never ship in the app. */
final class FieldNotes {
    private static void line(Canvas page,String value,int x,int y,int size,int color,boolean serif) {
        Paint p=new Paint(Paint.ANTI_ALIAS_FLAG);
        p.setColor(color);
        p.setTypeface(serif?Typeface.SERIF:Typeface.SANS_SERIF);
        p.setTextSize(size);
        page.drawText(value,x,y,p);
    }

    static void prepare(Reader reader,TextView progress) throws Exception {
        Context app=reader.getApplicationContext();
        try (SQLiteDatabase db=app.openOrCreateDatabase("library.db",0,null)) {
            for (String site:new String[]{"Valley","Ridge"}) {
                boolean ridge=site.equals("Ridge");
                String filename=site+" solar survey.pdf";
                String observation=ridge?"At noon, the ridge array produced 184 watts.":"The valley array reached 162 watts at noon.";
                File file=new File(app.getCacheDir(),filename);
                PdfDocument pdf=new PdfDocument();
                try (FileOutputStream stream=new FileOutputStream(file)) {
                    for (int n=1;n<=4;n++) {
                        PdfDocument.Page page=pdf.startPage(new PdfDocument.PageInfo.Builder(420,590,n).create());
                        Canvas paper=page.getCanvas();
                        int ink=0xff1b2625,second=0xff4d5d5c;
                        String[] titles={"Solar field notes","Output at noon","The shade test","Field protocol"};
                        line(paper,"FIELD RESEARCH     /     ENERGY",34,43,10,second,false);
                        line(paper,"0"+n,366,43,10,second,false);
                        Paint paint=new Paint();
                        paint.setColor(0xffaab7ae);
                        paper.drawLine(34,56,386,56,paint);
                        line(paper,titles[n-1],34,110,31,ink,true);
                        line(paper,site+" station   /   12 May",34,139,13,second,false);
                        line(paper,n==2?observation:"A fixed panel faced south during the spring survey.",34,184,14,ink,false);
                        line(paper,"The recorder sampled the panel every two hours.",34,205,14,ink,false);
                        line(paper,"Clear morning skies gave way to scattered clouds.",34,226,14,ink,false);
                        line(paper,"POWER OUTPUT    /    WATTS",34,282,10,second,false);
                        int[] watts=ridge?new int[]{66,122,184,155,115,52}:new int[]{54,110,162,140,92,45};
                        for (int i=0;i<6;i++) {
                            int left=34+i*60,y=439-watts[i]*2/3;
                            paint.setColor(i==2?0xff246452:0xffbfd0c7);
                            paper.drawRect(left,y,left+42,439,paint);
                            line(paper,""+watts[i],left+8,y-6,11,ink,false);
                            line(paper,(i==0?"08":""+(8+i*2))+":00",left+5,457,10,second,false);
                        }
                        line(paper,"Fig. "+n+"     Measured output across the daylight survey.",34,492,12,second,true);
                        paper.drawLine(34,531,386,531,paint);
                        line(paper,"Station archive     /     "+site,34,551,11,second,false);
                        pdf.finishPage(page);
                    }
                    pdf.writeTo(stream);
                } finally { pdf.close(); }
                String id=reader.ingest(Uri.fromFile(file),progress);
                String question="How much power did the array produce at noon?";
                Object[] note={id,1,observation,"match:"+(ridge?"184":"162"),question};
                db.execSQL("INSERT OR IGNORE INTO saved VALUES(?,?,?,?,?)",note);
                if (ridge) {
                    db.execSQL("INSERT OR IGNORE INTO saved VALUES(?,?,?,?,?)",
                        new Object[]{id,0,"The recorder sampled the panel every two hours.","match:sampled","How often was the panel sampled?"});
                    db.execSQL("INSERT INTO answers SELECT ?,?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM answers WHERE book=?)",
                        new Object[]{id,question,"The ridge array produced 184 watts at noon, its highest measurement of the day.",1,"match:184",id});
                    app.getSharedPreferences("reader",0).edit().putString("recent",id).putInt(id,0).commit();
                }
            }
        }
    }
}
