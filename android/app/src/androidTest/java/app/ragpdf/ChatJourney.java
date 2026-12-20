package app.ragpdf;

import android.app.*;
import android.content.*;
import android.graphics.*;
import android.os.*;
import android.view.*;
import android.view.inspector.WindowInspector;
import android.widget.*;
import org.json.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.BooleanSupplier;

/** Runs only in the instrumentation APK on a disposable emulator. No provider network requests. */
final class ChatJourney {
    private final Instrumentation test;
    private final Reader a;
    private final Conversations store;
    private boolean demo;
    private final AtomicInteger calls=new AtomicInteger();
    private volatile String sent;
    ChatJourney(Instrumentation t,Reader reader) { test=t; a=reader; store=a.chats; }

    static String contract(SharedPreferences prefs,String name,String question,String passage,byte[] image,
                           Answers.Transport mock) throws Exception {
        JSONObject body=Cloud.payload(name,Answers.model(prefs,name),512,"Only evidence",new JSONArray(),
            question+" "+passage,image);
        JSONObject result=mock.call(name,Answers.secret(prefs,name),"chat/completions",body);
        return result.getJSONArray("choices").getJSONObject(0).getJSONObject("message").getString("content");
    }

    private static final String TECHNICAL=
        "## Softmax and its gradient\n"+
        "\n"+
        "Softmax turns scores $z_i$ into probabilities that sum to $1$. It costs about $0.002 per call in this example.\n"+
        "\n"+
        "$$\\text{softmax}(z)_i = \\frac{e^{z_i}}{\\sum_j e^{z_j}}$$\n"+
        "\n"+
        "For a loss $L$, the gradient flows back through the Jacobian:\n"+
        "\n"+
        "$$J = \\begin{pmatrix} p_1(1-p_1) & -p_1 p_2 \\\\ -p_2 p_1 & p_2(1-p_2) \\end{pmatrix}$$\n"+
        "\n"+
        "Things to check:\n"+
        "\n"+
        "- Subtract $\\max_i z_i$ first, so $e^{z_i}$ cannot overflow\n"+
        "  - Use `float32` unless the range is huge\n"+
        "  - Keep the subtraction inside the function\n"+
        "- Log-softmax is more stable than `log(softmax(z))`\n"+
        "\n"+
        "```python\n"+
        "import numpy as np\n"+
        "\n"+
        "def softmax(z, axis=-1):\n"+
        "    z = z - z.max(axis=axis, keepdims=True)  # stability\n"+
        "    e = np.exp(z)\n"+
        "    return e / e.sum(axis=axis, keepdims=True)\n"+
        "```\n"+
        "\n"+
        "| Function | Output range | Gradient at 0 |\n"+
        "| --- | --- | --- |\n"+
        "| Sigmoid | $(0, 1)$ | $1/4$ |\n"+
        "| Softmax | simplex | depends on the other scores |\n"+
        "| ReLU | $[0, \\infty)$ | undefined |\n"+
        "\n"+
        "Longer reading: https://example.org/references/numerical-stability/softmax-and-log-sum-exp-in-practice";

    private static void check(boolean good,String label) {
        if (!good) throw new AssertionError(label);
    }
    private void until(BooleanSupplier ready,String label) throws Exception {
        for (int i=0;i<120;i++) { if (ready.getAsBoolean()) return; Thread.sleep(80); }
        throw new AssertionError(label);
    }
    private View find(View v,String text) {
        if (v.getVisibility()!=View.VISIBLE) return null;
        if (text.equals("Ask a question") && v instanceof TextView && !(v instanceof EditText)) return null;
        if (text.equals(v.getContentDescription()) ||
            (v instanceof TextView && text.contentEquals(((TextView)v).getText())) ||
            (text.equals("@page") && v instanceof PageImage && ((PageImage)v).getDrawable()!=null))
            return v;
        if (v instanceof ViewGroup) {
            ViewGroup group=(ViewGroup)v;
            for (int i=0;i<group.getChildCount();i++) {
                View hit=find(group.getChildAt(i),text);
                if (hit!=null) return hit;
            }
        }
        return null;
    }
    private View locate(String text) {
        View[] hit={null};
        test.runOnMainSync(()->{
            List<View> windows=WindowInspector.getGlobalWindowViews();
            for (int i=windows.size()-1;i>=0 && hit[0]==null;i--) hit[0]=find(windows.get(i),text);
        });
        return hit[0];
    }
    private View waitFor(String text) throws Exception {
        until(()->locate(text)!=null,"Missing "+text);
        return locate(text);
    }
    private void tap(String text) throws Exception {
        View v=waitFor(text);
        boolean[] ok={false};
        test.runOnMainSync(()->{
            View button=v;
            while (!button.isClickable() && button.getParent() instanceof View) button=(View)button.getParent();
            if (button.isEnabled()) ok[0]=button.performClick();
        });
        check(ok[0],"Inactive "+text);
        test.waitForIdleSync();
        if (demo) Thread.sleep(540);
    }
    private void type(String q) throws Exception {
        EditText edit=(EditText)waitFor("Ask a question");
        test.runOnMainSync(()->edit.setText(q));
        if (demo) Thread.sleep(420);
    }
    private String sql(String select) { return store.value(select); }
    private String latest(String col) { return sql("SELECT "+col+" FROM turns ORDER BY id DESC LIMIT 1"); }

    private String mock(Cloud job,String provider,String secret,JSONObject body,java.util.function.Consumer<String> text) throws Exception {
        calls.incrementAndGet();
        sent=body.toString();
        check(!sent.contains(secret) && body.getBoolean("stream"),"secret or stream");
        JSONArray messages=body.getJSONArray("messages");
        String q=messages.getJSONObject(messages.length()-1).getString("content");
        if (q.equals("Limit")) throw new Answers.Failure(429);
        if (q.equals("Unauthorized")) throw new Answers.Failure(401);
        if (q.equals("Pause")) {
            text.accept("One moment");
            for (int i=0;i<250 && !job.cancelled;i++) Thread.sleep(40);
            return "Cancelled";
        }
        if (q.equals("Disconnect")) { text.accept("Saved fragment"); throw new EOFException(); }
        String reply=q.contains("softmax")?TECHNICAL:q.contains("evidence")?"The survey recorded 184 watts at noon.":
            q.contains("second")?"Another thread.":q.contains("unit")?"Energy is measured in joules.":"Power is energy transferred per second.";
        text.accept(reply.substring(0,8));
        Thread.sleep(demo?550:90);
        text.accept(reply.substring(8));
        return q.equals("Short")?"Truncated":"Complete";
    }

    private void ask(String q,boolean confirm,String state) throws Exception {
        int n=calls.get();
        type(q); tap("Send message");
        if (confirm) tap("Send");
        until(()->!store.busy() && calls.get()>n,"completion");
        until(()->locate("Send message")!=null,"composer restored");
        check(state.equals(latest("state")) && calls.get()==n+1,"status or duplicate "+q);
    }

    private void scrollThread(int by) throws Exception {
        test.runOnMainSync(()->{
            List<View> windows=WindowInspector.getGlobalWindowViews();
            ScrollView[] hit={null};
            for (View w:windows) if (hit[0]==null) hit[0]=scroller(w);
            if (hit[0]!=null) hit[0].scrollBy(0,by);
        });
        test.waitForIdleSync();
    }
    private ScrollView scroller(View v) {
        if (v instanceof ScrollView) return (ScrollView)v;
        if (v instanceof ViewGroup) for (int i=0;i<((ViewGroup)v).getChildCount();i++) {
            ScrollView hit=scroller(((ViewGroup)v).getChildAt(i));
            if (hit!=null) return hit;
        }
        return null;
    }

    private void capture(String name) throws Exception {
        if (!demo) return;
        Thread.sleep(380);
        Bitmap bitmap=test.getUiAutomation().takeScreenshot();
        try (OutputStream out=a.openFileOutput(name+".png",0)) {
            bitmap.compress(Bitmap.CompressFormat.PNG,100,out);
        } finally { bitmap.recycle(); }
    }

    private void contracts() throws Exception {
        for (String name:new String[]{"OpenAI","Groq","xAI","Gemini","OpenRouter","Anthropic"}) {
            boolean claude="Anthropic".equals(name);
            JSONObject body=Cloud.payload(name,"test",4096,"Instruction",new JSONArray(),"hello",new byte[]{1});
            check(body.getInt(name.matches("Groq|OpenAI")?"max_completion_tokens":"max_tokens")==4096,"output limit");
            check(body.has("system")==claude && body.toString().contains(claude?"media_type":"image_url"),"image schema");
            String events=claude?
                "data: {\"type\":\"content_block_delta\",\"delta\":{\"type\":\"thinking_delta\",\"thinking\":\"hidden\"}}\n\n"+
                "data: {\"type\":\"content_block_delta\",\"delta\":{\"type\":\"text_delta\",\"text\":\"ok\"}}\n\n"+
                "data: {\"type\":\"message_delta\",\"delta\":{\"stop_reason\":\"end_turn\"}}\n\ndata: {\"type\":\"message_stop\"}\n":
                ": comment\n\ndata: {\"choices\":[{\"delta\":{\"reasoning\":\"hidden\",\"content\":\"ok\"},\"finish_reason\":null}]}\n\n"+
                "data: {\"choices\":[{\"delta\":{},\"finish_reason\":\"stop\"}]}\n\ndata: [DONE]\n";
            StringBuilder answer=new StringBuilder();
            String status=new Cloud().read(new ByteArrayInputStream(events.getBytes(StandardCharsets.UTF_8)),claude,answer::append);
            check(status.equals("Complete") && answer.toString().equals("ok"),"public SSE only");
        }
    }

    void run(String mode) throws Exception {
        store.transport=this::mock;
        demo=mode.equals("demo");
        check("chat".equals(a.mode),"chat home");
        if (mode.equals("geometry")) {
            EditText input=(EditText)waitFor("Ask a question");
            test.runOnMainSync(()->{ input.requestFocus(); input.getWindowInsetsController().show(WindowInsets.Type.ime()); });
            Thread.sleep(1200);
            WindowInsets bars=input.getRootWindowInsets();
            check(bars.isVisible(WindowInsets.Type.ime()),"no keyboard");
            Insets safe=bars.getInsets(WindowInsets.Type.displayCutout()|WindowInsets.Type.ime()|WindowInsets.Type.systemBars());
            for (String name:new String[]{"Send message","Ask a question","Conversation history"}) {
                View control=waitFor(name);
                int[] xy=new int[2]; control.getLocationInWindow(xy);
                check(xy[0]>=safe.left && xy[1]>=safe.top && xy[0]+control.getWidth()<=input.getRootView().getWidth()-safe.right &&
                    xy[1]+control.getHeight()<=input.getRootView().getHeight()-safe.bottom && control.getWidth()>0,"unsafe "+name);
            }
            return;
        }
        if (mode.equals("kill")) {
            test.runOnMainSync(()->a.choose(0));
            a.prefs.edit().putBoolean("consent."+Answers.provider(a.prefs),true).commit();
            type("Pause"); tap("Send message"); waitFor("One moment");
            type("Next question");
            Thread.sleep(15000);
            throw new AssertionError("Awaited process termination");
        }
        if (mode.equals("afterKill")) {
            check("Interrupted".equals(latest("state")) && "One moment".equals(latest("answer")),"process kill state");
            check("Next question".contentEquals(((EditText)waitFor("Ask a question")).getText()),"draft after kill");
            check(calls.get()==0,"unexpected retry");
            return;
        }
        if (mode.equals("resume")) {
            check("Remember my draft".contentEquals(((EditText)waitFor("Ask a question")).getText()),"draft restart");
            check("Interrupted".equals(latest("state")),"in-flight recovery");
            check("Saved fragment".equals(latest("answer")),"saved fragment");
            check(sql("SELECT id FROM turns WHERE question='Define power'")!=null &&
                sql("SELECT id FROM turns WHERE question='A second chat' AND chat<>"+a.chat)!=null,"thread count");
            check(Answers.saved(a.prefs,"Groq") && Answers.saved(a.prefs,"Gemini") && Answers.saved(a.prefs,"xAI"),"restart keys");
            tap("Conversation history"); tap("A second chat"); waitFor("Another thread.");
            return;
        }
        if (mode.equals("upgrade")) {
            check("1".equals(sql("PRAGMA user_version")),"migration");
            check(sql("SELECT id FROM turns WHERE answer LIKE 'The ridge array produced%'")!=null,"legacy conversation");
            check(sql("SELECT book FROM saved WHERE body LIKE '%watts%'")!=null,"old notebook");
            check(Answers.stored(a.getSharedPreferences("test",0),"Gemini").equals("gemini-test"),"old key");
            return;
        }
        if (mode.equals("fresh")) check("0".equals(sql("SELECT count(*) FROM books")),"empty library");
        contracts();
        String seed=UUID.randomUUID().toString();
        boolean configured=false;
        for (String name:new String[]{"xAI","Gemini","Groq","xAI"}) {
            Answers.save(a.prefs,name,name.equals("xAI")?"grok-3":name.equals("Gemini")?"gemini-2.5-flash":"llama-3.3-70b-versatile",
                configured && name.equals("xAI")?"":seed+name);
            configured=true;
            check(Answers.saved(a.prefs,name),"profile");
        }
        a.prefs.edit().remove("consent.xAI").remove("consent.Groq").remove("consent.Gemini").commit();
        test.runOnMainSync(()->a.choose(0));
        ask("Define power",true,"Complete");
        long first=a.chat;
        check(!sent.contains("passage") && !sent.contains("evidence"),"general prompt");
        ask("What is the energy unit?",false,"Complete");
        check(sent.contains("Define power") && sent.contains("transferred"),"follow-up");
        capture("direct");
        // A technical answer is typeset natively: math, code, a table and a long URL, all inside the screen.
        ask("Explain softmax",false,"Complete");
        check(latest("answer").contains("\\frac"),"technical answer kept as written");
        waitFor("softmax(z)ᵢ = (e^(zᵢ))/(∑ⱼ e^(zⱼ))");
        waitFor("Copy code");
        capture("technical-end");
        scrollThread(-Integer.MAX_VALUE/4);
        capture("technical-start");
        scrollThread(1500);
        capture("technical-mid");
        tap("New chat"); ask("A second chat",false,"Complete");
        check(!sent.contains("Define power") && first!=a.chat,"isolated");
        tap("Conversation history"); capture("history"); tap("Define power");
        check(a.chat==first,"history resume");
        if (mode.equals("fresh")) return;
        if (mode.equals("ci") || demo) {
            TextView[] progress={null};
            test.runOnMainSync(()->progress[0]=new TextView(a));
            FieldNotes.prepare(a,progress[0]);
        }
        tap("Attach documents"); tap("Ridge solar survey.pdf"); capture("attach"); tap("Apply");
        if (!demo) {
            int initial=calls.get();
            type("Qzxyyjunk9876"); tap("Send message"); tap("Send");
            waitFor("Missing evidence. Nothing sent.");
            check(calls.get()==initial,"no evidence was sent");
        }
        // Consent covers one chat, provider and document set. The rejected send above already confirmed it,
        // so the next send in this context is not asked again; a changed set (below) is.
        ask("What was produced at noon?",demo,"Complete");
        check(sent.contains("184") && !sent.contains("energy unit"),"grounding");
        String label=sql("SELECT title||' · p. '||(page+1) FROM sources ORDER BY rowid DESC LIMIT 1");
        tap(label); waitFor("@page"); capture("citation"); tap("Open in reader"); waitFor("@page");
        test.runOnMainSync(()->a.fullScreen(true));
        test.runOnMainSync(a::back);
        tap("Conversation");
        if (mode.equals("ci")) {
            File file=new File(a.getCacheDir(),"Valley solar survey.pdf");
            test.runOnMainSync(()->a.importForChat(android.net.Uri.fromFile(file)));
            waitFor("2 PDFs");
        } else { tap("Attach documents"); tap("Valley solar survey.pdf"); tap("Apply"); }
        ask("Compare noon watts",true,"Complete");
        check(sent.contains("162") && sent.contains("184"),"multiple sources");
        capture("multiple");
        if (!demo) {
            tap("Attach documents"); tap("Compare documents");
            EditText fact=(EditText)waitFor("Fact or phrase");
            test.runOnMainSync(()->fact.setText("noon"));
            tap("Find evidence");
            EditText cell=(EditText)waitFor("Your value");
            test.runOnMainSync(()->cell.setText("184 W"));
            check("184 W".equals(sql("SELECT value FROM facts WHERE fact='noon' LIMIT 1")),"comparison value");
            tap("Close");
        }
        tap("Attach documents"); tap("Detach all");
        ask("Back to general",false,"Complete");
        check(!sent.contains("noon") && !sent.contains("184") && !sent.contains("evidence"),"detached documents");
        tap("xAI · grok-3"); tap("xAI"); tap("Groq"); tap("Save");
        waitFor("Groq · llama-3.3-70b-versatile"); capture("provider");
        if (demo) return;
        tap("Save answer"); tap("Save answer");
        check("1".equals(sql("SELECT count(*) FROM memos WHERE turn=(SELECT min(id) FROM turns WHERE chat="+a.chat+")")),"deduplicate");
        tap("Notebook"); tap("Create study cards"); tap("Ridge solar survey.pdf");
        check(StudyCards.blank("At noon, the ridge array produced 184 watts.").contains("____"),"cloze");
        tap("Close");
        tap("Chat");
        type("Pause"); tap("Send message"); tap("Send");
        waitFor("One moment");
        Answers.save(a.prefs,"Gemini","gemini-2.5-flash","");
        tap("Stop"); waitFor("Cancelled");
        check("One moment".equals(latest("answer")) && latest("provider").equals("Groq"),"partial cancellation");
        ask("Unauthorized",true,"Check your key and account access.");
        ask("Limit",false,"Provider limit reached. Try later.");
        check(Answers.stored(a.prefs,"Gemini").equals(seed+"Gemini"),"auth retained");
        ask("Short",false,"Truncated");
        ask("Disconnect",false,"Interrupted");
        check("Saved fragment".equals(latest("answer")),"partial recovery");
        type("Remember my draft");
        store.db.execSQL("UPDATE turns SET state='Sending' WHERE id=(SELECT max(id) FROM turns)");
    }
}
