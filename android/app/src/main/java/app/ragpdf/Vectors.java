package app.ragpdf;

import android.content.SharedPreferences;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import java.io.*;
import java.nio.ByteBuffer;
import java.util.*;
import java.util.function.*;
import org.json.*;

/** Per-book opt-in. A replacement remains invisible until all vectors have been validated. */
final class Vectors implements AutoCloseable {
    private static final String PROBE = "RAG-PDF embedding space verification: satellite, quartz, water.";
    private final Mini mini;
    private final Answers.Transport http;
    private final String provider,model,secret;
    final String space;
    private byte[] calibration;

    Vectors(File dir,SharedPreferences prefs,boolean install) throws Exception {
        this(dir,prefs,install,Answers::request);
    }

    Vectors(File dir,SharedPreferences prefs,boolean install,Answers.Transport transport) throws Exception {
        http=transport;
        if (prefs==null) {
            mini = new Mini(dir,install);
            provider=model=secret=null;
            space="mini:"+Mini.MODEL+":wp256-mean-v1";
        } else {
            mini=null;
            provider=Answers.provider(prefs);
            model=prefs.getString("model","");
            secret=Answers.secret(prefs,provider);
            space="cloud:"+provider+":"+model+":plain-v1";
            if (!space.equals(cloudSpace(prefs))) throw new IOException();
        }
    }

    static String cloudSpace(SharedPreferences prefs) {
        return "cloud:"+Answers.provider(prefs)+":"+prefs.getString("model","")+":plain-v1";
    }

    static void schema(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE IF NOT EXISTS spaces(book TEXT PRIMARY KEY,space TEXT,probe BLOB)");
        db.execSQL("CREATE TABLE IF NOT EXISTS vectors(book TEXT,pid INTEGER PRIMARY KEY,vector BLOB)");
        db.execSQL("CREATE TABLE IF NOT EXISTS staging(pid INTEGER PRIMARY KEY,vector BLOB)");
    }

    private static byte[] normalize(float[] v) throws IOException {
        double norm=0;
        for (float x : v) norm+=(double)x*x;
        if (!(norm>0) || !Double.isFinite(norm)) throw new IOException();
        ByteBuffer b = ByteBuffer.allocate(4*v.length);
        for (float x : v) b.putFloat((float)(x/Math.sqrt(norm)));
        return b.array();
    }

    private static double dot(byte[] a,byte[] b) throws IOException {
        if (a.length!=b.length) throw new IOException();
        ByteBuffer x=ByteBuffer.wrap(a), y=ByteBuffer.wrap(b);
        double score=0;
        while (x.hasRemaining()) score+=x.getFloat()*y.getFloat();
        if (!Double.isFinite(score)) throw new IOException();
        return score;
    }

    private List<byte[]> encode(List<String> inputs) throws Exception {
        List<byte[]> results = new ArrayList<>();
        if (mini!=null) {
            if (calibration==null) calibration=normalize(mini.embed(PROBE));
            for (String text : inputs) results.add(normalize(mini.embed(text)));
            return results;
        }
        JSONArray batch = new JSONArray().put(PROBE);
        for (String text : inputs) batch.put(text);
        JSONObject response = http.call(provider,secret,"embeddings",
            new JSONObject().put("model",model).put("input",batch));
        if (!response.optString("model",model).equals(model)) throw new IOException();
        JSONArray rows = response.getJSONArray("data");
        if (rows.length()!=batch.length()) throw new IOException();
        for (int i=0;i<rows.length();i++) {
            JSONObject row = rows.getJSONObject(i);
            if (row.optInt("index",i==0 && provider.equals("Gemini") ? 0 : -1)!=i) throw new IOException();
            JSONArray numbers = row.getJSONArray("embedding");
            if (numbers.length()<1 || numbers.length()>16384) throw new IOException();
            float[] v = new float[numbers.length()];
            for (int j=0;j<v.length;j++) v[j]=(float)numbers.getDouble(j);
            byte[] vec=normalize(v);
            if (i==0) {
                if (calibration!=null && dot(calibration,vec)<0.9999875) throw new IOException();
                calibration=vec;
            } else {
                if (vec.length!=calibration.length) throw new IOException();
                results.add(vec);
            }
        }
        return results;
    }

    void build(SQLiteDatabase db,String id,BooleanSupplier cancelled,IntConsumer progress) throws Exception {
        db.execSQL("DELETE FROM staging");
        int count=0;
        try (Cursor rows=db.rawQuery("SELECT rowid,substr(body,1,3000) FROM passages WHERE book=? ORDER BY rowid",new String[]{id})) {
            if (rows.getCount()<1 || rows.getCount()>5000) throw new IOException();
            while (count<rows.getCount()) {
                if (cancelled.getAsBoolean()) throw new InterruptedException();
                List<String> texts=new ArrayList<>();
                List<Long> ids=new ArrayList<>();
                while (ids.size()<8 && rows.moveToNext()) {
                    ids.add(rows.getLong(0));
                    texts.add(rows.getString(1));
                }
                List<byte[]> batch=encode(texts);
                db.beginTransaction();
                try {
                    for (int i=0;i<ids.size();i++)
                        db.execSQL("INSERT INTO staging VALUES(?,?)",new Object[]{ids.get(i),batch.get(i)});
                    db.setTransactionSuccessful();
                } finally { db.endTransaction(); }
                count+=ids.size();
                progress.accept(count);
            }
            if (cancelled.getAsBoolean()) throw new InterruptedException();
            db.beginTransaction();
            try {
                db.execSQL("DELETE FROM vectors WHERE book=?",new Object[]{id});
                db.execSQL("INSERT INTO vectors SELECT ?,pid,vector FROM staging",new Object[]{id});
                db.execSQL("INSERT OR REPLACE INTO spaces VALUES(?,?,?)",new Object[]{id,space,calibration});
                db.execSQL("DELETE FROM staging");
                db.setTransactionSuccessful();
            } finally { db.endTransaction(); }
        } finally { db.execSQL("DELETE FROM staging"); }
    }

    List<Long> rank(SQLiteDatabase db,String id,String query,List<Long> lexical) throws Exception {
        try (Cursor c=db.rawQuery("SELECT probe FROM spaces WHERE book=? AND space=?",new String[]{id,space})) {
            if (!c.moveToFirst()) throw new IOException();
            calibration=c.getBlob(0);
        }
        byte[] q=encode(Collections.singletonList(query)).get(0);
        Map<Long,Double> scores = new HashMap<>();
        try (Cursor c=db.rawQuery("SELECT pid,vector FROM vectors WHERE book=?",new String[]{id})) {
            while (c.moveToNext()) scores.put(c.getLong(0),dot(q,c.getBlob(1)));
        }
        List<Long> ids = new ArrayList<>(scores.keySet());
        ids.sort(Comparator.comparingDouble((Long i)->scores.get(i)).reversed());
        Map<Long,Double> fused = new HashMap<>();
        int n=0;
        for (Long i : ids) fused.put(i,1.0/(60+(++n)));
        n=0;
        for (Long i : lexical) fused.merge(i,1.0/(60+(++n)),Double::sum);
        ids.sort(Comparator.comparingDouble((Long i)->fused.get(i)).reversed());
        return ids.subList(0,Math.min(25,ids.size()));
    }

    public void close() throws Exception { if (mini!=null) mini.close(); }
}
