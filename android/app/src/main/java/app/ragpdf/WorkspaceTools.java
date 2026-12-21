package app.ragpdf;

import android.app.Dialog;
import android.database.Cursor;
import android.widget.*;
import java.util.*;

/** Contextual library, notebook and study actions. Only explicit picks are exported. */
final class WorkspaceTools {
    private final Reader h;
    WorkspaceTools(Reader host) { h=host; }

    void library() {
        LinearLayout body=h.form();
        Dialog d=h.panel("Library options",body,false);
        String[] labels={"Recent first","Title","Most pages"};
        for (int i=0;i<labels.length;i++) {
            int sort=i;
            h.action(body,labels[i],()->{
                h.prefs.edit().putInt("sort",sort).apply();
                d.dismiss(); h.library();
            });
        }
        List<String> ids=new ArrayList<>();
        h.label(body,"Choose PDFs to export or compare",15);
        try (Cursor c=h.db.rawQuery("SELECT id,title FROM books ORDER BY title COLLATE NOCASE",null)) {
            while (c.moveToNext()) {
                String id=c.getString(0);
                CheckBox b=new CheckBox(h);
                b.setText(c.getString(1)); b.setTextColor(h.ink);
                b.setOnCheckedChangeListener((v,on)->{ if (on) ids.add(id); else ids.remove(id); });
                body.addView(b);
            }
        }
        h.action(body,"Export selected PDFs",()->{
            if (ids.isEmpty()) { h.notice("Choose a PDF first."); return; }
            d.dismiss(); h.exportFiles(new ArrayList<>(ids),null);
        });
        h.action(body,"Compare selected",()->{
            if (ids.size()<2 || ids.size()>6) { h.notice("Choose two to six PDFs."); return; }
            d.dismiss(); h.workspace(ids);
        });
    }

    void notebook() {
        LinearLayout body=h.form();
        Dialog d=h.panel("Notebook tools",body,false);
        h.action(body,"Study decks",()->{ d.dismiss(); decks(); });
        EditText term=h.field(body,"Search notes and passages");
        CheckBox passages=new CheckBox(h);
        passages.setText("Only passages"); passages.setTextColor(h.ink);
        body.addView(passages);
        LinearLayout rows=h.column();
        Set<String> selected=new LinkedHashSet<>();
        h.action(body,"Export selected",()->{
            if (selected.isEmpty()) { h.notice("Select notes or passages first."); return; }
            d.dismiss(); h.exportFiles(null,new HashSet<>(selected));
        });
        h.action(body,"Export full Notebook",()->{ d.dismiss(); h.exportFiles(null,Collections.emptySet()); });
        body.addView(rows);
        Runnable search=()->{
            rows.removeAllViews();
            String word=term.getText().toString().trim();
            String sql="SELECT * FROM ("+NOTES+") WHERE (instr(lower(content),lower(?)) OR instr(lower(ref),lower(?))) "+
                (passages.isChecked()?"AND id LIKE 's%' ":"")+"LIMIT 101";
            try (Cursor c=h.db.rawQuery(sql,new String[]{word,word})) {
                while (c.moveToNext()) {
                    if (c.getPosition()==100) { h.label(rows,"Refine search to see more.",14); break; }
                    String id=c.getString(0);
                    CheckBox box=new CheckBox(h);
                    box.setText(c.getString(2)+"\n"+c.getString(1));
                    box.setTextColor(h.ink);
                    box.setMaxLines(5);
                    box.setChecked(selected.contains(id));
                    box.setOnCheckedChangeListener((v,on)->{ if (on) selected.add(id); else selected.remove(id); });
                    rows.addView(box);
                }
                if (c.getCount()==0) h.label(rows,"No matching entries.",15);
            }
        };
        ChatDesk.watch(term,s->search.run());
        passages.setOnCheckedChangeListener((v,b)->search.run());
        search.run();
    }

    static final String NOTES="SELECT 'm'||m.id AS id,coalesce(m.draft,m.body,'') AS content,"+
        "coalesce((SELECT group_concat(title||' p. '||(page+1),', ') FROM sources WHERE turn=m.turn),'Note') AS ref FROM memos m "+
        "UNION ALL SELECT 's'||s.rowid,s.body,coalesce(b.title,'Removed PDF')||' p. '||(s.page+1) FROM saved s LEFT JOIN books b ON b.id=s.book";

    private void decks() {
        LinearLayout body=h.form();
        Dialog d=h.panel("Study decks",body,false);
        h.action(body,"Create deck",()->{ d.dismiss(); edit(0,""); });
        try (Cursor c=h.db.rawQuery("SELECT id,name,cursor FROM decks ORDER BY name",null)) {
            while (c.moveToNext()) {
                long id=c.getLong(0);
                String title=c.getString(1);
                int index=c.getInt(2);
                h.heading(body,title,18);
                h.action(body,"Review deck",()->{
                    d.dismiss(); h.deck=id; h.notebook(index,true);
                });
                h.action(body,"Edit deck",()->{ d.dismiss(); edit(id,title); });
            }
        }
    }

    private void edit(long id,String title) {
        LinearLayout body=h.form();
        Dialog d=h.panel("Edit deck",body,false);
        EditText field=h.field(body,"Deck name");
        field.setText(title);
        Set<Long> chosen=new LinkedHashSet<>();
        h.label(body,"Choose questions from saved passages. Edit questions in Notebook.",15);
        try (Cursor c=h.db.rawQuery("SELECT s.rowid,s.question,m.deck FROM saved s LEFT JOIN members m ON "+
                "m.entry=s.rowid AND m.deck=? WHERE s.question<>'' ORDER BY s.rowid DESC",new String[]{""+id})) {
            while (c.moveToNext()) {
                long entry=c.getLong(0);
                CheckBox b=new CheckBox(h);
                b.setText(c.getString(1)); b.setTextColor(h.ink);
                b.setOnCheckedChangeListener((v,on)->{ if (on) chosen.add(entry); else chosen.remove(entry); });
                b.setChecked(!c.isNull(2)); body.addView(b);
            }
        }
        h.primary(body,"Save deck",()->{
            String name=field.getText().toString().trim();
            if (name.isEmpty() || name.length()>100 || chosen.isEmpty()) {
                field.setError("Enter a unique name and select at least one question."); return;
            }
            h.db.beginTransaction();
            try {
                long key=id;
                if (id==0) {
                    android.content.ContentValues row=new android.content.ContentValues();
                    row.put("name",name);
                    key=h.db.insertOrThrow("decks",null,row);
                } else {
                    h.db.execSQL("UPDATE decks SET name=?,cursor=0 WHERE id=?",new Object[]{name,id});
                    h.db.delete("members","deck=?",new String[]{""+id});
                }
                for (long entry:chosen) h.db.execSQL("INSERT INTO members VALUES(?,?)",new Object[]{key,entry});
                h.db.setTransactionSuccessful();
            } catch (android.database.SQLException e) { field.setError("Cannot save. Check name and free space."); return; }
            finally { h.db.endTransaction(); }
            d.dismiss(); decks();
        });
        if (id!=0) h.action(body,"Remove deck",()->h.confirm("Remove deck?","Saved passages and reviews will stay.","Remove",()->{
            h.db.beginTransaction();
            try {
                h.db.delete("members","deck=?",new String[]{""+id});
                h.db.delete("decks","id=?",new String[]{""+id});
                h.db.setTransactionSuccessful();
            } finally { h.db.endTransaction(); }
            d.dismiss(); decks();
        }));
    }
}