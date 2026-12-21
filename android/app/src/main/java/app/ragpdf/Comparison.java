package app.ragpdf;

import android.app.Dialog;
import android.database.Cursor;
import android.widget.*;
import java.util.*;
import java.util.concurrent.Executor;

/** A narrow screen presents a fact at a time. All rows retain their PDF and locator. */
final class Comparison {
    private final Reader host;
    private final Executor worker;
    private int version;
    Comparison(Reader host,Executor worker) { this.host=host; this.worker=worker; }

    void pick() {
        LinearLayout body=host.form();
        Dialog dialog=host.panel("Compare PDFs",body,false);
        List<String> ids=new ArrayList<>();
        try (Cursor c=host.db.rawQuery("SELECT id,title FROM books ORDER BY rowid DESC",null)) {
            while (c.moveToNext()) {
                String id=c.getString(0);
                Button button=host.button(body,c.getString(1));
                button.setOnClickListener(v->{
                    if (!ids.remove(id)) {
                        if (ids.size()>=6) { host.notice("Choose up to six PDFs."); return; }
                        ids.add(id);
                    }
                    button.setSelected(ids.contains(id));
                    host.glyph(button,button.isSelected()?R.drawable.folio_check:R.drawable.folio_file,host.ink,18);
                });
            }
        }
        host.primary(body,"Compare",()->{
            if (ids.size()<2) { host.notice("Choose at least two documents."); return; }
            dialog.dismiss(); show(ids);
        });
    }

    void show(List<String> ids) {
        LinearLayout body=host.form(),rows=host.column();
        Dialog dialog=host.panel("Compare PDFs",body,false);
        EditText term=host.field(body,"Fact or phrase");
        host.label(body,"Separate up to five facts with semicolons. Check differences against each source.",14);
        List<java.util.function.Supplier<String>> export=new ArrayList<>();
        Button find=host.primary(body,"Find evidence",()->{
            Set<String> queries=new LinkedHashSet<>();
            for (String q:term.getText().toString().split(";")) if (!q.isBlank()) queries.add(q.trim());
            if (queries.isEmpty() || queries.size()>5 || queries.stream().anyMatch(q->q.length()>100)) {
                term.setError("Enter one to five facts of up to 100 characters each."); return;
            }
            rows.removeAllViews(); export.clear();
            int ticket=++version;
            for (String fact:queries) {
            host.heading(rows,fact,18);
            for (String book:ids) {
                LinearLayout item=host.column();
                rows.addView(item,Folio.FILL,Folio.WRAP);
                host.heading(item,host.title(book),17);
                int slot=export.size();
                export.add(null);
                TextView pending=host.label(item,"Searching…",15);
                worker.execute(()->{
                    try {
                        Conversations.Source src=Conversations.find(host.db,null,book,fact);
                        String prior=host.chats.value("SELECT value FROM facts WHERE book=? AND fact=?",book,fact);
                        host.runOnUiThread(()->{
                            if (!dialog.isShowing() || version!=ticket) return;
                            item.removeView(pending);
                            if (src==null) host.label(item,"No matching evidence.",15);
                            else {
                                host.quote(item,src.body,17);
                                host.source(item,"Open p. "+(src.page+1),()->{
                                    dialog.dismiss(); host.evidence(book,src.page,src.boxes);
                                });
                            }
                            EditText cell=host.field(item,"Your value");
                            cell.setText(prior);
                            String citation=src==null?"No matching evidence":("p. "+(src.page+1)+"\n"+src.body);
                            export.set(slot,()->fact+" — "+host.title(book)+"\n"+citation+"\nYour value: "+cell.getText());
                            ChatDesk.watch(cell,s->{
                                try {
                                    host.db.execSQL("INSERT OR REPLACE INTO facts VALUES(?,?,?,?,?)",
                                        new Object[]{fact,book,s,src==null?-1:src.page,src==null?"":src.boxes});
                                } catch (android.database.SQLException e) { cell.setError("Value not saved."); }
                            });
                            host.divider(item);
                        });
                    } catch (RuntimeException failure) {
                        host.runOnUiThread(()->pending.setText(R.string.cannot_read));
                    }
                });
            }
            }
        });
        host.action(body,"Export comparison",()->{
            if (export.isEmpty() || export.contains(null)) { host.notice("Finish finding evidence first."); return; }
            StringBuilder output=new StringBuilder();
            for (java.util.function.Supplier<String> entry:export) output.append(entry.get()).append("\n\n");
            host.exportComparison(output.toString());
        });
        Set<String> saved=new TreeSet<>();
        for (String id:ids) try (Cursor c=host.db.rawQuery("SELECT fact FROM facts WHERE book=?",new String[]{id})) {
            while (c.moveToNext()) saved.add(c.getString(0));
        }
        for (String fact:saved) host.action(body,fact,()->{ term.setText(fact); find.performClick(); });
        body.addView(rows,Folio.FILL,Folio.WRAP);
    }
}
