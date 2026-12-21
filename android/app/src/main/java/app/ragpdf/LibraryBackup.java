package app.ragpdf;

import android.content.SharedPreferences;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import java.io.*;
import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.util.*;

/** Versioned logical snapshot. Never execute database files or SQL supplied by a backup. */
final class LibraryBackup {
    private static final String[] TABLES={
        "books id,title,pages", "passages book,page,body,boxes", "saved rowid,book,page,body,boxes,question",
        "chats id,title,draft,epoch,updated", "attached chat,book",
        "turns id,chat,epoch,question,answer,state,provider,model,scope",
        "sources turn,book,title,page,boxes,body", "memos id,turn,body,draft",
        "review entry,known", "facts fact,book,value,page,boxes", "pins chat", "schedule entry,days,due",
        "bookmarks book,page", "decks id,name,cursor", "members deck,entry", "grades id,entry,known,reviewed"
    };
    private static final int MAX_FIELD=600000;
    private static final long LIMIT=1024L*1024*1024;
    private static void require(boolean ok) throws IOException {
        if (!ok) throw new IOException("Invalid or oversized backup");
    }

    static void write(SQLiteDatabase db,SharedPreferences prefs,File files,OutputStream stream,boolean originals) throws Exception {
        MessageDigest hash=MessageDigest.getInstance("SHA-256");
        try (DataOutputStream out=new DataOutputStream(new DigestOutputStream(new BufferedOutputStream(stream),hash))) {
            db.beginTransactionNonExclusive();
            try {
                out.writeUTF("RAG-PDF/Android/2");
                out.writeBoolean(originals);
                for (String spec:TABLES) {
                    String[] parts=spec.split(" ");
                    try (Cursor c=db.rawQuery("SELECT "+parts[1]+" FROM "+parts[0],null)) {
                        require(c.getCount()<=250000);
                        out.writeInt(c.getCount());
                        while (c.moveToNext()) {
                            for (int i=0;i<c.getColumnCount();i++) {
                                if (c.isNull(i)) { out.writeInt(-1); continue; }
                                byte[] data=c.getString(i).getBytes(StandardCharsets.UTF_8);
                                require(data.length<=MAX_FIELD);
                                out.writeInt(data.length);
                                out.write(data);
                            }
                            if (parts[0].equals("books")) {
                                String id=c.getString(0);
                                require(id.matches("[a-f0-9]{1,64}"));
                                out.writeInt(prefs.getInt(id,0));
                                if (originals) {
                                    File pdf=new File(files,id+".pdf");
                                    require(pdf.length()>0 && pdf.length()<=67108864);
                                    out.writeInt((int)pdf.length());
                                    try (InputStream in=new FileInputStream(pdf)) { in.transferTo(out); }
                                }
                            }
                            require(out.size()<=LIMIT);
                        }
                    }
                }
                out.write(hash.digest());
                out.flush();
                db.setTransactionSuccessful();
            } finally { db.endTransaction(); }
        }
    }

    static final class Preview {
        int books,chats,notes;
        byte[] digest;
        boolean originals;
        String summary() {
            return chats+" chats, "+books+" documents, "+notes+" notes and passages. "+
                (originals?"Includes original PDFs.":"Reimport the original PDFs to read their pages.")+
                " Restore requires an empty library and chat history. Use only your own backups.";
        }
    }

    // First pass only previews. Second pass must read identical bytes, even from a changing content URI.
    static Preview read(InputStream stream,SQLiteDatabase db,SharedPreferences prefs,File files,Preview approved) throws Exception {
        Preview result=new Preview();
        MessageDigest hash=MessageDigest.getInstance("SHA-256");
        Map<String,Integer> positions=new HashMap<>();
        long remaining=LIMIT;
        boolean apply=approved!=null;
        try (DataInputStream in=new DataInputStream(new DigestInputStream(new BufferedInputStream(stream),hash))) {
            String format=in.readUTF();
            boolean legacy=format.equals("RAG-PDF/Android/1");
            require(legacy || format.equals("RAG-PDF/Android/2"));
            result.originals=in.readBoolean();
            if (apply) db.beginTransaction();
            try {
                if (apply) {
                    db.execSQL("DELETE FROM chats WHERE title='' AND draft='' AND NOT EXISTS (SELECT 1 FROM turns WHERE chat=chats.id) AND NOT EXISTS (SELECT 1 FROM attached WHERE chat=chats.id)");
                    for (String spec:TABLES) try (Cursor c=db.rawQuery("SELECT 1 FROM "+spec.split(" ")[0]+" LIMIT 1",null)) {
                        require(!c.moveToFirst());
                    }
                }
                for (String spec:TABLES) {
                    if (legacy && spec.startsWith("bookmarks ")) break;
                    String[] parts=spec.split(" "),columns=parts[1].split(",");
                    String table=parts[0];
                    int count=in.readInt();
                    require(count>=0 && count<=250000);
                    if (table.equals("books")) result.books=count;
                    if (table.equals("chats")) result.chats=count;
                    if (table.equals("saved") || table.equals("memos")) result.notes+=count;
                    String insert="INSERT INTO "+table+"("+parts[1]+") VALUES("+String.join(",",Collections.nCopies(columns.length,"?"))+")";
                    for (int row=0;row<count;row++) {
                        Object[] values=new Object[columns.length];
                        for (int i=0;i<columns.length;i++) {
                            int size=in.readInt();
                            require(size>=-1 && size<=MAX_FIELD && (remaining-=4+size)>=0);
                            if (size<0) {
                                require(table.equals("memos") && (columns[i].equals("turn") || columns[i].equals("draft")));
                                continue;
                            }
                            byte[] raw=new byte[size];
                            in.readFully(raw);
                            String value=new String(raw,StandardCharsets.UTF_8);
                            if (columns[i].equals("book") || (table.equals("books") && i==0))
                                require(value.matches("[a-f0-9]{1,64}"));
                            values[i]=value;
                        }
                        if (table.equals("books")) {
                            String id=(String)values[0];
                            int page=in.readInt();
                            require(page>=0 && page<500 && positions.put(id,page)==null);
                            if (result.originals) {
                                int bytes=in.readInt();
                                require(bytes>0 && bytes<=67108864 && (remaining-=bytes)>=0);
                                copyPdf(in,bytes,id,apply?files:null);
                            }
                        }
                        if (apply) db.execSQL(insert,values);
                    }
                }
                result.digest=hash.digest();
                byte[] stored=new byte[32];
                in.readFully(stored);
                require(in.read()==-1 && MessageDigest.isEqual(stored,result.digest));
                if (apply) {
                    require(MessageDigest.isEqual(approved.digest,result.digest));
                    db.execSQL("UPDATE turns SET state='Interrupted' WHERE state='Sending'");
                    db.setTransactionSuccessful();
                }
            } finally { if (apply) db.endTransaction(); }
        }
        if (apply) {
            SharedPreferences.Editor edit=prefs.edit();
            for (String k:prefs.getAll().keySet()) if (k.startsWith("sent.") || k.startsWith("consent.")) edit.remove(k);
            positions.forEach(edit::putInt);
            edit.remove("currentChat").apply();
        }
        return result;
    }

    private static void copyPdf(DataInputStream in,int size,String id,File files) throws Exception {
        MessageDigest hash=MessageDigest.getInstance("SHA-256");
        File tmp=files==null?null:new File(files,"restore.part");
        try {
            try (OutputStream out=tmp==null?null:new FileOutputStream(tmp)) {
                byte[] chunk=new byte[65536];
                while (size>0) {
                    int n=Math.min(size,chunk.length);
                    in.readFully(chunk,0,n);
                    hash.update(chunk,0,n);
                    if (out!=null) out.write(chunk,0,n);
                    size-=n;
                }
            }
            require(new BigInteger(1,hash.digest()).toString(16).equals(id));
            if (tmp!=null) {
                // Only content-addressed files can survive an interrupted transaction.
                File target=new File(files,id+".pdf");
                if (!target.exists()) require(tmp.renameTo(target));
                else try (InputStream existing=new FileInputStream(target)) {
                    byte[] block=new byte[65536];
                    for (int n;(n=existing.read(block))!=-1;) hash.update(block,0,n);
                    require(new BigInteger(1,hash.digest()).toString(16).equals(id));
                }
            }
        } finally { if (tmp!=null) tmp.delete(); }
    }
}
