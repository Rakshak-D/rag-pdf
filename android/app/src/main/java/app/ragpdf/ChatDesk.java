package app.ragpdf;

import android.app.Dialog;
import android.content.*;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.graphics.Bitmap;
import android.os.Bundle;
import android.text.*;
import android.view.*;
import android.widget.*;
import java.util.*;
import java.util.function.Consumer;

/** Conversation presentation. Reader owns document navigation and imports. */
abstract class ChatDesk extends Folio {
    SQLiteDatabase db;
    SharedPreferences prefs;
    Conversations chats;
    long chat;
    String mode;
    Runnable up;
    boolean fromChat;
    private int pageSize=16;
    private long shown;
    private EditText draftField;
    private int keepScroll=-1;

    abstract void configure(int target);
    abstract void notice(String message);
    abstract void evidence(String id,int page,String boxes);
    abstract void attachImport();
    abstract void open(String book,int page,String boxes);
    abstract void startChatScreen();
    abstract void notebook(int offset,boolean study);
    abstract void workspace(List<String> books);

    void restoreChat(Bundle state) {
        chat=state==null?prefs.getLong("currentChat",0):state.getLong("chat");
        fromChat=state!=null && state.getBoolean("fromChat");
        if (chat!=0 && chats.value("SELECT title FROM chats WHERE id=?",""+chat)==null) chat=0;
    }

    void choose(long id) {
        chat=id;
        pageSize=16;
        prefs.edit().putLong("currentChat",id).apply();
        conversation();
    }

    static void watch(EditText input,Consumer<String> listener) {
        input.addTextChangedListener(new TextWatcher(){
            public void beforeTextChanged(CharSequence s,int a,int b,int c) {}
            public void onTextChanged(CharSequence s,int a,int b,int c) {}
            public void afterTextChanged(Editable text) { listener.accept(text.toString()); }
        });
    }

    void conversation() {
        if (chat==0) {
            String empty=chats.value("SELECT id FROM chats WHERE title='' AND draft='' AND NOT EXISTS "+
                "(SELECT 1 FROM attached WHERE chat=chats.id) AND NOT EXISTS (SELECT 1 FROM turns WHERE chat=chats.id) LIMIT 1");
            chat=empty==null?chats.create(""):Long.parseLong(empty);
        }
        prefs.edit().putLong("currentChat",chat).apply();
        fromChat=false;
        startChatScreen();
        String id=""+chat;
        LinearLayout top=bar("New chat",null,null);
        String title=chats.value("SELECT title FROM chats WHERE id=?",id);
        if (title!=null && !title.isEmpty()) ((TextView)top.getChildAt(0)).setText(title);
        icon(top,R.drawable.folio_chat,"Conversation history",this::historyList);
        icon(top,R.drawable.folio_plus,"New chat",()->choose(0));
        icon(top,R.drawable.folio_more,"Conversation options",this::options);
        divider(root);
        LinearLayout messages=list();
        ScrollView scroll=(ScrollView)messages.getParent();
        List<String> books=chats.books(chat);
        // A fast error may finish while constructing the view. Use one job snapshot
        // for Stop, Send and the observer so a disabled Send is never left behind.
        long active=chats.runningChat();
        boolean busy=active!=0;
        LinearLayout compose=column();
        pad(compose,10,6);
        root.addView(compose,FILL,WRAP);
        LinearLayout controls=row(compose);
        Button attach=icon(controls,R.drawable.folio_layers,"Attach documents",this::attachments);
        attach.setEnabled(active!=chat);
        if (!books.isEmpty()) {
            Button count=source(controls,books.size()+" PDF"+(books.size()==1?"":"s"),this::attachments);
            count.setEnabled(attach.isEnabled());
            count.setMaxWidth(dp(95));
            ellipsis(count);
        }
        Button provider=action(controls,prefs.contains("key")?Answers.provider(prefs)+" · "+prefs.getString("model",""):"Set up answers",()->configure(0));
        provider.setContentDescription("Answer model, "+provider.getText());
        ellipsis(provider);
        flex(controls,provider);
        LinearLayout bottom=row(compose);
        EditText input=draftField=field(bottom,"Ask a question");
        input.setFilters(new InputFilter[]{new InputFilter.LengthFilter(8000)});
        input.setMaxLines(getResources().getConfiguration().screenHeightDp<480?1:3);
        input.setText(chats.value("SELECT draft FROM chats WHERE id=?",id));
        input.setSelection(input.length());
        flex(bottom,input);
        watch(input,s->{
            if (draftField!=input || !input.isAttachedToWindow()) return;
            try { db.execSQL("UPDATE chats SET draft=?,updated=? WHERE id=?",new Object[]{s,System.currentTimeMillis(),id}); }
            catch (android.database.SQLException e) { input.setError("Draft not saved. Check storage."); }
        });
        if (active!=0 && active!=chat) action(messages,"Return to active chat",()->choose(active));
        if (active==chat) {
            action(bottom,"Stop",()->chats.cancel(chat));
        } else {
            Button send=icon(bottom,R.drawable.folio_arrowup,"Send message",()->{
                String q=input.getText().toString().trim();
                if (q.isEmpty()) { input.setError("Enter a question."); return; }
                request(q);
            });
            surface(send,wash,radius,0);
            send.setEnabled(!busy);
        }
        drawThread(messages,scroll,books);
        if (busy) observe(messages,scroll);
        enter(compose);
    }

    private void request(String q) {
        if (!prefs.contains("key")) { configure(0); return; }
        if (chats.busy()) { notice("Finish or stop the current answer first."); return; }
        List<String> ids=chats.books(chat);
        String key="consent."+Answers.provider(prefs);
        Runnable send=()->sendTurn(q,prefs,null,null);
        if (!ids.isEmpty() || !prefs.getBoolean(key,false)) {
            String detail=ids.isEmpty()?"Your question and recent conversation will be sent.":"Your question, matching passages and recent messages with these PDFs will be sent.";
            confirm("Send to "+Answers.provider(prefs)+"?",detail+" Charges may apply.","Send",()->{
                if (ids.isEmpty()) prefs.edit().putBoolean(key,true).apply();
                send.run();
            });
        } else send.run();
    }

    private void sendTurn(String q,SharedPreferences slot,Conversations.Source source,Bitmap image) {
        try {
            String memory=prefs.getBoolean("useMemory",false)?prefs.getString("memory",""):"";
            if (chats.send(chat,q,slot,source,image,prefs.getInt("answerLimit",2048),memory)) conversation();
            else notice("Check your answer provider or stop the active request.");
        } catch (android.database.SQLException e) { notice("Could not save the question. Check free space."); }
    }

    void askSelection(String book,String title,int page,String boxes,String text,String q,SharedPreferences slot,Bitmap image) {
        if (chats.busy()) { notice("Finish or stop the current answer first."); return; }
        chat=chats.create("");
        chats.attach(chat,Collections.singletonList(book));
        sendTurn(q,slot,new Conversations.Source(book,title,page,boxes,text),image);
    }

    private TextView liveAnswer;
    private void observe(LinearLayout items,ScrollView scroll) {
        items.postDelayed(()->{
            if (!items.isAttachedToWindow() || isDestroyed()) return;
            if (!chats.busy()) {
                if (scroll.canScrollVertically(1)) keepScroll=scroll.getScrollY();
                conversation();
                return;
            }
            if (shown!=chats.changes && liveAnswer!=null) {
                boolean follow=!scroll.canScrollVertically(1);
                shown=chats.changes;
                String body=chats.value("SELECT answer FROM turns WHERE chat=? AND state='Sending'",""+chat);
                if (body!=null && !body.isEmpty()) liveAnswer.setText(body);
                if (follow) scroll.post(()->scroll.scrollTo(0,items.getHeight()));
            }
            observe(items,scroll);
        },160);
    }

    private void drawThread(LinearLayout items,ScrollView scroll,List<String> books) {
        liveAnswer=null;
        shown=chats.changes;
        try (Cursor c=db.rawQuery("SELECT id,question,answer,state,provider,model,scope,epoch FROM "+
                "(SELECT * FROM turns WHERE chat=? ORDER BY id DESC LIMIT ?) ORDER BY id",
                new String[]{""+chat,""+(pageSize+1)})) {
            if (c.getCount()==0) {
                gap(items,18);
                if (books.isEmpty()) {
                    heading(items,"Ask a question",24);
                    label(items,"Chat directly or attach PDFs from your library.",16);
                } else for (String id:books) label(items,chats.value("SELECT title FROM books WHERE id=?",id),17);
                if (!prefs.contains("key")) primary(items,"Choose provider",()->configure(0));
            }
            if (c.getCount()>pageSize) {
                c.moveToFirst();
                action(items,"Earlier messages",()->{ pageSize+=16; conversation(); });
            }
            while (c.moveToNext()) {
                long turn=c.getLong(0);
                String question=c.getString(1),answer=c.getString(2),status=c.getString(3);
                gap(items,14);
                TextView q=text(items,question,medium,16,ink);
                surface(q,tint,round,0);
                pad(q,14,11);
                q.setTextIsSelectable(true);
                label(items,c.getString(6)+(c.getString(4).isEmpty()?"":" · "+c.getString(4)+" · "+c.getString(5)),13);
                boolean pending=status.equals("Sending");
                if (pending || !answer.isEmpty()) {
                    TextView reply=quote(items,pending && answer.isEmpty()?"Answering…":answer,19);
                    if (pending) liveAnswer=reply;
                }
                if (!pending && !status.equals("Complete")) label(items,status,15);
                try (Cursor s=db.rawQuery("SELECT book,title,page,boxes,EXISTS(SELECT 1 FROM books WHERE id=book) FROM sources WHERE turn=?",
                        new String[]{""+turn})) {
                    while (s.moveToNext()) {
                        String book=s.getString(0),title=s.getString(1),boxes=s.getString(3);
                        int page=s.getInt(2);
                        if (s.getInt(4)==0) label(items,title+" · Removed",14);
                        else if (page<0) label(items,title+" · No passage",14);
                        else source(items,title+" · p. "+(page+1),()->evidence(book,page,boxes));
                    }
                }
                if (!pending) {
                    LinearLayout actions=row(items);
                    if (!answer.isEmpty()) {
                        icon(actions,R.drawable.folio_copy,"Copy answer",()->getSystemService(android.content.ClipboardManager.class)
                            .setPrimaryClip(ClipData.newPlainText("Answer",answer)));
                        icon(actions,R.drawable.folio_bookmark,"Save answer",()->{
                            db.execSQL("INSERT OR IGNORE INTO memos(turn,body) VALUES(?,?)",new Object[]{turn,answer});
                            notice("Saved in Notebook.");
                        });
                    }
                    boolean same=c.getString(6).matches("General|PDF") && (""+c.getLong(7)).equals(
                        chats.value("SELECT epoch FROM chats WHERE id=?",""+chat));
                    if (same && c.isLast() && !chats.busy()) action(actions,status.equals("Complete")?"Regenerate":"Retry",
                        ()->{ if (draftField.getText().length()==0) request(question); else notice("Save your draft in a new chat first."); });
                }
                divider(items);
            }
        }
        int restore=keepScroll;
        keepScroll=-1;
        if (restore>=0) scroll.post(()->scroll.scrollTo(0,restore));
        else if (pageSize==16) scroll.post(()->scroll.scrollTo(0,items.getHeight()));
    }

    private void historyList() {
        LinearLayout body=form();
        EditText input=field(body,"Search conversations");
        LinearLayout results=column();
        body.addView(results,FILL,WRAP);
        Dialog d=panel("Conversations",body,false);
        Consumer<String> search=word->{
            results.removeAllViews();
            try (Cursor c=db.rawQuery("SELECT id,title,draft FROM chats WHERE (title<>'' OR draft<>'' OR EXISTS "+
                    "(SELECT 1 FROM attached WHERE chat=chats.id)) AND (instr(lower(title),lower(?)) OR instr(lower(draft),lower(?)) "+
                    "OR EXISTS(SELECT 1 FROM turns WHERE chat=chats.id AND (instr(lower(question),lower(?)) OR instr(lower(answer),lower(?))))) "+
                    "ORDER BY updated DESC LIMIT 100",new String[]{word,word,word,word})) {
                if (c.getCount()==0) label(results,"No conversations found.",16);
                while (c.moveToNext()) {
                    long id=c.getLong(0);
                    String title=c.getString(1);
                    tool(results,title.isEmpty()?"Draft":title,c.getString(2),0,()->{ d.dismiss(); choose(id); });
                }
            }
        };
        watch(input,search);
        search.accept("");
    }

    private void options() {
        LinearLayout body=form();
        Dialog d=panel("Conversation",body,false);
        EditText name=field(body,"Conversation name");
        name.setText(chats.value("SELECT title FROM chats WHERE id=?",""+chat));
        action(body,"Rename",()->{
            String title=name.getText().toString().trim();
            if (title.isEmpty() || title.length()>120) { name.setError("Enter 1 to 120 characters."); return; }
            db.execSQL("UPDATE chats SET title=? WHERE id=?",new Object[]{title,chat});
            d.dismiss(); conversation();
        });
        action(body,"Delete conversation",()->{
            if (chats.active(chat)) { notice("Stop the current answer first."); return; }
            d.dismiss();
            confirm("Delete conversation?","Saved notes and your PDFs will stay in the library.","Delete",()->{
                chats.delete(chat); choose(0);
            });
        });
    }

    void attachments() {
        if (chats.active(chat)) { notice("Stop the current answer first."); return; }
        LinearLayout body=form();
        Dialog d=panel("Documents",body,false);
        tool(body,"Import PDF","",R.drawable.folio_plus,()->{ d.dismiss(); attachImport(); });
        label(body,"Changing documents starts a fresh context. Earlier messages stay here.",15);
        List<String> ids=new ArrayList<>(chats.books(chat));
        LinearLayout rows=column();
        try (Cursor c=db.rawQuery("SELECT id,title FROM books ORDER BY rowid DESC",null)) {
            while (c.moveToNext()) {
                String id=c.getString(0);
                LinearLayout line=row(rows);
                Button pick=button(line,c.getString(1));
                flex(line,pick);
                icon(line,R.drawable.folio_right,"Open "+c.getString(1),()->{
                    d.dismiss();
                    fromChat=true;
                    open(id,prefs.getInt(id,0),"");
                });
                pick.setGravity(Gravity.START|Gravity.CENTER_VERTICAL);
                Runnable refresh=()->{
                    pick.setSelected(ids.contains(id));
                    glyph(pick,pick.isSelected()?R.drawable.folio_check:R.drawable.folio_file,pick.isSelected()?olive:muted,20);
                };
                refresh.run();
                pick.setOnClickListener(v->{
                    if (!ids.remove(id)) {
                        if (ids.size()==6) { notice("Choose up to six PDFs."); return; }
                        ids.add(id);
                    }
                    refresh.run();
                });
            }
        }
        primary(body,"Apply",()->{ d.dismiss(); chats.attach(chat,ids); conversation(); });
        action(body,"Detach all",()->{ d.dismiss(); chats.attach(chat,Collections.emptyList()); conversation(); });
        action(body,"Compare documents",()->{
            if (ids.size()<2) { notice("Select at least two documents."); return; }
            d.dismiss(); chats.attach(chat,ids); conversation(); workspace(ids);
        });
        body.addView(rows,FILL,WRAP);
    }

    void answerPreferences(LinearLayout items) {
        tool(items,"Answer length",prefs.getInt("answerLimit",2048)+" tokens maximum",0,()->{
            LinearLayout form=form();
            Dialog d=panel("Answer length",form,false);
            label(form,"Your provider can enforce a lower limit or reject unsupported values.",15);
            for (int limit:new int[]{512,1024,2048,4096,8192}) action(form,limit+" tokens",()->{
                prefs.edit().putInt("answerLimit",limit).apply();
                d.dismiss(); settings();
            });
        });
        tool(items,"Memory",prefs.getBoolean("useMemory",false)?"On":"Off",0,()->{
            LinearLayout form=form();
            Dialog d=panel("Memory",form,true);
            label(form,"When enabled, these preferences are sent with every answer and image question. Never enter secrets.",15);
            EditText instructions=field(form,"Response preferences");
            instructions.setFilters(new InputFilter[]{new InputFilter.LengthFilter(1200)});
            instructions.setText(prefs.getString("memory",""));
            Switch enabled=new Switch(this);
            enabled.setText(R.string.include_memory);
            enabled.setTextColor(ink);
            enabled.setMinHeight(dp(48));
            enabled.setChecked(prefs.getBoolean("useMemory",false));
            form.addView(enabled,FILL,WRAP);
            primary(form,"Save",()->{
                prefs.edit().putString("memory",instructions.getText().toString()).putBoolean("useMemory",enabled.isChecked()).apply();
                d.dismiss(); settings();
            });
        });
    }

    abstract void settings();
}
