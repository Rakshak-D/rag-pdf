package app.ragpdf;

import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Intent;
import android.graphics.Typeface;
import android.net.Uri;
import android.text.*;
import android.text.method.LinkMovementMethod;
import android.text.style.*;
import android.view.Gravity;
import android.view.View;
import android.widget.*;
import java.util.*;
import java.util.regex.*;

/** Draws a model answer natively: paragraphs, headings, nested lists, quotes, code, tables and math.
 *  Everything becomes text, spans and plain views, so nothing a model writes can become markup or script.
 *  Wide content (code, tables, display math) scrolls sideways inside its own block instead of clipping.
 *  While an answer streams, blocks that are already complete keep their views; only the tail is rebuilt. */
final class Rich {
    private final ChatDesk ui;
    Rich(ChatDesk desk) { ui=desk; }

    private static final class Block {
        String kind,text="",lang="";
        boolean open;
        int level;
        String marker="";
        List<String[]> rows=new ArrayList<>();
        String key() { return kind+"|"+level+"|"+marker+"|"+lang+"|"+open+"|"+text+"|"+rows.size()+"|"+(rows.isEmpty()?"":Arrays.toString(rows.get(rows.size()-1))); }
    }

    private static final Pattern FENCE=Pattern.compile("^\\s{0,3}(```+|~~~+)\\s*([\\w+#.-]*)\\s*$");
    private static final Pattern HEADING=Pattern.compile("^\\s{0,3}(#{1,6})\\s+(.*?)\\s*#*\\s*$");
    private static final Pattern ITEM=Pattern.compile("^(\\s*)([-*+•]|\\d{1,3}[.)])\\s+(.*)$");
    private static final Pattern TABLE_RULE=Pattern.compile("^\\s*\\|?\\s*:?-{2,}:?\\s*(\\|\\s*:?-{2,}:?\\s*)*\\|?\\s*$");
    private static final Pattern BEGIN=Pattern.compile("^\\s*\\\\begin\\{([A-Za-z*]+)\\}.*$");

    private List<Block> blocks(String source) {
        List<Block> out=new ArrayList<>();
        String[] lines=source.replace("\r\n","\n").replace('\r','\n').split("\n",-1);
        StringBuilder para=new StringBuilder();
        Deque<Integer> indents=new ArrayDeque<>();
        Runnable flush=()->{
            if (para.toString().trim().isEmpty()) { para.setLength(0); return; }
            Block b=new Block(); b.kind="p"; b.text=para.toString().trim(); out.add(b); para.setLength(0);
        };
        for (int i=0;i<lines.length;i++) {
            String line=lines[i];
            Matcher fence=FENCE.matcher(line);
            if (fence.matches()) {
                flush.run();
                Block b=new Block(); b.kind="code"; b.lang=fence.group(2); b.open=true;
                StringBuilder code=new StringBuilder();
                int j=i+1;
                for (;j<lines.length;j++) {
                    if (lines[j].trim().startsWith(fence.group(1).substring(0,3))) { b.open=false; break; }
                    if (code.length()>0) code.append('\n');
                    code.append(lines[j]);
                }
                b.text=code.toString();
                out.add(b);
                i=j;
                continue;
            }
            String trim=line.trim();
            if (trim.startsWith("$$") || trim.startsWith("\\[") || BEGIN.matcher(line).matches()) {
                String closer=trim.startsWith("$$")?"$$":trim.startsWith("\\[")?"\\]":null;
                Matcher begin=BEGIN.matcher(line);
                String env=begin.matches()?"\\end{"+begin.group(1)+"}":null;
                String open=closer!=null?trim.substring(2):line;
                if (closer!=null && open.contains(closer)) {
                    flush.run();
                    Block b=new Block(); b.kind="math"; b.text=open.substring(0,open.indexOf(closer)); out.add(b);
                    continue;
                }
                if (closer!=null || env!=null) {
                    flush.run();
                    String end=closer!=null?closer:env;
                    StringBuilder tex=new StringBuilder(open);
                    boolean done=env!=null && line.contains(env);
                    int j=i;
                    while (!done && ++j<lines.length) {
                        if (lines[j].contains(end)) { done=true; tex.append('\n').append(lines[j],0,lines[j].indexOf(end)+(env!=null?end.length():0)); break; }
                        tex.append('\n').append(lines[j]);
                    }
                    Block b=new Block(); b.kind="math"; b.text=tex.toString(); b.open=!done; out.add(b);
                    i=done?j:lines.length;
                    continue;
                }
            }
            if (trim.isEmpty()) { flush.run(); continue; }
            if (!ITEM.matcher(line).matches() && !line.startsWith("  ")) indents.clear();
            Matcher head=HEADING.matcher(line);
            if (head.matches()) { flush.run(); Block b=new Block(); b.kind="h"; b.level=head.group(1).length(); b.text=head.group(2); out.add(b); continue; }
            if (trim.startsWith("|") && i+1<lines.length && TABLE_RULE.matcher(lines[i+1]).matches()) {
                flush.run();
                Block b=new Block(); b.kind="table";
                b.rows.add(cells(trim));
                int j=i+2;
                for (;j<lines.length && lines[j].trim().startsWith("|");j++) b.rows.add(cells(lines[j].trim()));
                out.add(b);
                i=j-1;
                continue;
            }
            Matcher item=ITEM.matcher(line);
            if (item.matches()) {
                flush.run();
                Block b=new Block(); b.kind="li";
                int indent=item.group(1).replace("\t","    ").length();
                while (!indents.isEmpty() && indents.peek()>indent) indents.pop();
                if (indents.isEmpty() || indents.peek()<indent) indents.push(indent);
                b.level=Math.min(4,indents.size()-1);
                b.marker=Character.isDigit(item.group(2).charAt(0))?item.group(2):"•";
                b.text=item.group(3);
                // A wrapped line belongs to the item above it.
                while (i+1<lines.length && !lines[i+1].trim().isEmpty() && lines[i+1].startsWith("  ") && !ITEM.matcher(lines[i+1]).matches())
                    b.text+=" "+lines[++i].trim();
                out.add(b);
                continue;
            }
            if (trim.startsWith(">")) {
                flush.run();
                Block b=new Block(); b.kind="quote"; b.text=trim.replaceFirst("^>\\s?","");
                while (i+1<lines.length && lines[i+1].trim().startsWith(">")) b.text+=" "+lines[++i].trim().replaceFirst("^>\\s?","");
                out.add(b);
                continue;
            }
            if (trim.matches("^(-{3,}|\\*{3,}|_{3,})$")) { flush.run(); Block b=new Block(); b.kind="rule"; out.add(b); continue; }
            if (para.length()>0) para.append(' ');
            para.append(trim);
        }
        flush.run();
        return out;
    }

    private static String[] cells(String row) {
        String body=row.replaceAll("^\\|","").replaceAll("\\|\\s*$","");
        String[] parts=body.split("(?<!\\\\)\\|",-1);
        for (int i=0;i<parts.length;i++) parts[i]=parts[i].trim().replace("\\|","|");
        return parts;
    }

    // ----- inline -----

    private static final Pattern INLINE=Pattern.compile(
        "(?<code>`+)(?<c>.+?)\\k<code>|\\$\\$(?<d>.+?)\\$\\$|\\\\\\((?<p>.+?)\\\\\\)|(?<![\\\\$\\w])\\$(?<m>(?=[^\\s$])[^$\\n]*?[^\\s$\\\\]|[^\\s$\\\\])\\$(?![\\d\\w])|"+
        "\\*\\*(?<b>.+?)\\*\\*|(?<![\\w*])\\*(?<i>[^*\\s][^*]*?)\\*(?![\\w*])|\\[(?<lt>[^\\]]+)\\]\\((?<lu>https?://[^)\\s]+)\\)|(?<u>https?://[^\\s<>)\\]]+)");

    CharSequence inline(String text,float size) {
        SpannableStringBuilder out=new SpannableStringBuilder();
        Matcher m=INLINE.matcher(text);
        int last=0;
        while (m.find()) {
            out.append(text,last,m.start());
            int from=out.length();
            if (m.group("c")!=null) {
                out.append(m.group("c"));
                out.setSpan(new TypefaceSpan("monospace"),from,out.length(),0);
                out.setSpan(new BackgroundColorSpan(ui.tint),from,out.length(),0);
                out.setSpan(new RelativeSizeSpan(.86f),from,out.length(),0);
            } else if (m.group("d")!=null || m.group("p")!=null || m.group("m")!=null) {
                String src=m.group("d")!=null?m.group("d"):m.group("p")!=null?m.group("p"):m.group("m");
                String plain=Tex.text(src);
                // A fraction, root, sum or matrix is drawn as real mathematics in the line; simple expressions stay text.
                android.text.style.ReplacementSpan drawn=plain.isEmpty() || plain.contains("\n")?null
                    :Typeset.inline(ui,src,android.util.TypedValue.applyDimension(android.util.TypedValue.COMPLEX_UNIT_SP,size,ui.getResources().getDisplayMetrics()));
                out.append(plain);
                if (drawn!=null) out.setSpan(drawn,from,out.length(),Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
            } else if (m.group("b")!=null) {
                out.append(inline(m.group("b"),size));
                out.setSpan(new StyleSpan(Typeface.BOLD),from,out.length(),0);
            } else if (m.group("i")!=null) {
                out.append(inline(m.group("i"),size));
                out.setSpan(new StyleSpan(Typeface.ITALIC),from,out.length(),0);
            } else {
                String label=m.group("lt")!=null?m.group("lt"):m.group("u");
                String url=m.group("lu")!=null?m.group("lu"):m.group("u");
                out.append(label);
                final String target=url.replaceAll("[.,;:!?]+$","");
                out.setSpan(new ClickableSpan(){
                    @Override public void onClick(View v) {
                        try { v.getContext().startActivity(new Intent(Intent.ACTION_VIEW,Uri.parse(target))); }
                        catch (RuntimeException ignored) {}
                    }
                    @Override public void updateDrawState(TextPaint paint) { paint.setColor(ui.ink); paint.setUnderlineText(true); }
                },from,out.length(),0);
            }
            last=m.end();
        }
        out.append(text,last,text.length());
        return out;
    }

    private TextView prose(String text,int size,Typeface face) {
        TextView t=new TextView(ui);
        t.setTypeface(face);
        t.setTextSize(size);
        t.setTextColor(ui.ink);
        t.setIncludeFontPadding(false);
        t.setLineSpacing(ui.dp(2),1.14f);
        t.setHighlightColor(ui.dark?0x60d9f04a:0x80d9f04a);
        t.setText(inline(text,size));
        t.setTextIsSelectable(true);
        t.setMovementMethod(LinkMovementMethod.getInstance());
        // Long unbroken strings (URLs, identifiers) wrap instead of widening the screen.
        t.setBreakStrategy(android.graphics.text.LineBreaker.BREAK_STRATEGY_SIMPLE);
        t.setHyphenationFrequency(android.text.Layout.HYPHENATION_FREQUENCY_NONE);
        return t;
    }

    private View view(Block b) {
        int dp5=ui.dp(5);
        switch (b.kind) {
            case "h": {
                TextView t=prose(b.text,b.level<=1?23:b.level==2?20:18,ui.bold);
                t.setAccessibilityHeading(true);
                t.setLetterSpacing(-.02f);
                return pad(t,0,b.level<=2?10:6,0,2);
            }
            case "li": {
                LinearLayout row=new LinearLayout(ui);
                row.setBaselineAligned(false);
                row.setGravity(Gravity.TOP);
                if (b.marker.equals("•")) {
                    // A drawn dot sits on the first line's centre in every font; a glyph would depend on fallback.
                    View dot=new View(ui);
                    dot.setBackground(ui.shape(ui.muted,3,0));
                    LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(ui.dp(6),ui.dp(6));
                    lp.topMargin=ui.dp(9);
                    lp.leftMargin=ui.dp(4);
                    lp.rightMargin=ui.dp(14);
                    dot.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
                    row.addView(dot,lp);
                } else {
                    TextView mark=new TextView(ui);
                    mark.setText(b.marker);
                    mark.setTypeface(ui.medium);
                    mark.setTextSize(16);
                    mark.setTextColor(ui.muted);
                    mark.setIncludeFontPadding(false);
                    mark.setMinWidth(ui.dp(24));
                    mark.setPadding(0,ui.dp(2),ui.dp(4),0);
                    mark.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
                    row.addView(mark,new LinearLayout.LayoutParams(-2,-2));
                }
                TextView t=prose(b.text,18,ui.serif);
                row.addView(t,new LinearLayout.LayoutParams(0,-2,1));
                return pad(row,b.level*18,dp5/2,0,dp5/2);
            }
            case "quote": {
                TextView t=prose(b.text,18,ui.serif);
                t.setTextColor(ui.secondary);
                t.setPadding(ui.dp(14),0,0,0);
                LinearLayout box=new LinearLayout(ui);
                View bar=new View(ui);
                bar.setBackgroundColor(ui.edge);
                box.addView(bar,ui.dp(3),-1);
                box.addView(t,new LinearLayout.LayoutParams(0,-2,1));
                return pad(box,0,6,0,6);
            }
            case "rule": {
                View rule=new View(ui);
                rule.setBackgroundColor(ui.line);
                LinearLayout box=new LinearLayout(ui);
                box.addView(rule,-1,Math.max(1,ui.dp(1)/2));
                return pad(box,0,10,0,10);
            }
            case "code": return code(b);
            case "math": return math(b);
            case "table": return table(b);
            default: return pad(prose(b.text,18,ui.serif),0,4,0,4);
        }
    }

    private View pad(View v,int left,int top,int right,int bottom) {
        FrameLayout box=new FrameLayout(ui);
        box.addView(v,new FrameLayout.LayoutParams(-1,-2));
        box.setPadding(ui.dp(left),ui.dp(top),ui.dp(right),ui.dp(bottom));
        return box;
    }

    private HorizontalScrollView sideways(View inner) {
        HorizontalScrollView scroll=new HorizontalScrollView(ui);
        scroll.setHorizontalScrollBarEnabled(false);
        scroll.setOverScrollMode(View.OVER_SCROLL_NEVER);
        scroll.addView(inner);
        return scroll;
    }

    private View code(Block b) {
        LinearLayout box=ui.column();
        ui.surface(box,ui.sub,ui.radius,ui.line);
        LinearLayout bar=new LinearLayout(ui);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setPadding(ui.dp(12),0,ui.dp(2),0);
        TextView lang=new TextView(ui);
        lang.setText(b.lang.isEmpty()?"Code":b.lang);
        lang.setTypeface(ui.mono);
        lang.setTextSize(11);
        lang.setTextColor(ui.muted);
        lang.setIncludeFontPadding(false);
        lang.setSingleLine(true);
        lang.setEllipsize(android.text.TextUtils.TruncateAt.END);
        bar.addView(lang,new LinearLayout.LayoutParams(0,-2,1));
        if (!b.open) {
            Button copy=ui.action(bar,"Copy",()->ui.getSystemService(android.content.ClipboardManager.class)
                .setPrimaryClip(ClipData.newPlainText("Code",b.text)));
            copy.setTextSize(12);
            copy.setTextColor(ui.secondary);
            copy.setContentDescription("Copy code");
            copy.setMinHeight(ui.dp(40));
            copy.setMinWidth(ui.dp(56));
            ui.pad(copy,8,0);
            Button expand=ui.action(bar,"Expand",()->{
                TextView full=new TextView(ui);
                full.setTypeface(ui.mono);
                full.setTextSize(13);
                full.setTextColor(ui.ink);
                full.setIncludeFontPadding(false);
                full.setLineSpacing(ui.dp(2),1f);
                full.setHorizontallyScrolling(true);
                full.setText(Syntax.highlight(b.text,b.lang,ui));
                full.setTextIsSelectable(true);
                inspect(b.lang.isEmpty()?"Code":b.lang,full,new String[][]{{"Copy code",b.text}});
            });
            expand.setTextSize(12);
            expand.setTextColor(ui.secondary);
            expand.setContentDescription("Expand code");
            expand.setMinHeight(ui.dp(40));
            expand.setMinWidth(ui.dp(56));
            ui.pad(expand,8,0);
        } else bar.setMinimumHeight(ui.dp(34));
        box.addView(bar,-1,-2);
        TextView body=new TextView(ui);
        body.setTypeface(ui.mono);
        body.setTextSize(13);
        body.setTextColor(ui.ink);
        body.setIncludeFontPadding(false);
        body.setLineSpacing(ui.dp(2),1f);
        body.setHorizontallyScrolling(true);
        body.setText(Syntax.highlight(b.text,b.lang,ui));
        body.setTextIsSelectable(true);
        body.setPadding(ui.dp(12),0,ui.dp(14),ui.dp(12));
        box.addView(sideways(body),-1,-2);
        return pad(box,0,8,0,8);
    }

    private View math(Block b) {
        if (b.open) {
            // A formula still being written stays as its source until it closes, so the page does not jump.
            TextView pending=new TextView(ui);
            pending.setText(b.text);
            pending.setTypeface(ui.mono);
            pending.setTextSize(14);
            pending.setTextColor(ui.muted);
            pending.setIncludeFontPadding(false);
            pending.setPadding(ui.dp(4),ui.dp(10),ui.dp(4),ui.dp(10));
            pending.setContentDescription("Formula in progress");
            return pad(sideways(pending),0,2,0,2);
        }
        Typeset.MathView formula=Typeset.view(ui,b.text,sp(20),true);
        if (formula==null) {
            TextView t=new TextView(ui);
            t.setText(Tex.text(b.text));
            t.setTypeface(ui.serif);
            t.setTextSize(18);
            t.setTextColor(ui.ink);
            return pad(t,0,6,0,6);
        }
        formula.setOnClickListener(v->inspectEquation(b.text));
        formula.setContentDescription(formula.plain);
        formula.setAccessibilityDelegate(new View.AccessibilityDelegate(){
            @Override public void onInitializeAccessibilityNodeInfo(View host,android.view.accessibility.AccessibilityNodeInfo info) {
                super.onInitializeAccessibilityNodeInfo(host,info);
                info.setClassName(Button.class.getName());
                info.addAction(new android.view.accessibility.AccessibilityNodeInfo.AccessibilityAction(
                    android.view.accessibility.AccessibilityNodeInfo.ACTION_CLICK,"Open full size"));
            }
        });
        HorizontalScrollView scroll=sideways(formula);
        // A formula wider than the screen fades at its edge and scrolls inside its own block.
        scroll.setHorizontalFadingEdgeEnabled(true);
        scroll.setFadingEdgeLength(ui.dp(28));
        FrameLayout center=new FrameLayout(ui);
        center.addView(scroll,new FrameLayout.LayoutParams(-2,-2,Gravity.CENTER_HORIZONTAL));
        return pad(center,0,2,0,2);
    }

    private float sp(float size) {
        return android.util.TypedValue.applyDimension(android.util.TypedValue.COMPLEX_UNIT_SP,size,ui.getResources().getDisplayMetrics());
    }

    private void copy(String label,String text) {
        ui.getSystemService(ClipboardManager.class).setPrimaryClip(ClipData.newPlainText(label,text));
        ui.notice("Copied.");
    }

    /** A wide formula, table or code block at full size, with its source one tap away. */
    private void inspect(String title,View content,String[][] copies) {
        LinearLayout body=ui.column();
        ui.pad(body,16,8);
        body.addView(sideways(content),-1,-2);
        LinearLayout footer=ui.column();
        footer.setPadding(ui.dp(16),ui.dp(4),ui.dp(16),ui.dp(12));
        Actions row=ui.actions(footer);
        ui.sheet(title,body,footer,false);
        for (String[] c:copies) ui.action(row,c[0],()->copy(title,c[1]));
    }

    private void inspectEquation(String source) {
        Typeset.MathView big=Typeset.view(ui,source,sp(28),true,ui.getResources().getDisplayMetrics().widthPixels-ui.dp(64));
        if (big==null) return;
        big.setContentDescription(big.plain);
        inspect("Equation",big,new String[][]{{"Copy LaTeX",source.trim()},{"Copy as text",big.plain}});
    }

    private TableLayout grid(Block b) {
        TableLayout grid=new TableLayout(ui);
        int cols=0;
        for (String[] r:b.rows) cols=Math.max(cols,r.length);
        for (int r=0;r<b.rows.size();r++) {
            TableRow row=new TableRow(ui);
            if (r==0) row.setBackgroundColor(ui.sub);
            String[] cells=b.rows.get(r);
            for (int c=0;c<cols;c++) {
                TextView cell=new TextView(ui);
                String value=c<cells.length?cells[c]:"";
                cell.setText(inline(value,15));
                cell.setTypeface(r==0?ui.bold:ui.regular);
                cell.setTextSize(15);
                cell.setTextColor(r==0?ui.ink:ui.secondary);
                cell.setIncludeFontPadding(false);
                cell.setLineSpacing(0,1.1f);
                cell.setMinWidth(ui.dp(96));
                cell.setMaxWidth(ui.dp(240));
                // Words wrap between words; only one unbroken token wider than the cell may break.
                cell.setBreakStrategy(android.graphics.text.LineBreaker.BREAK_STRATEGY_SIMPLE);
                cell.setHyphenationFrequency(android.text.Layout.HYPHENATION_FREQUENCY_NONE);
                boolean numeric=r>0 && value.trim().matches("^[−+-]?\\s*\\d[\\d,.\\s]*(?:[eE][−+-]?\\d+)?\\s*(?:%|[a-zA-Zµμ]{1,4})?$");
                cell.setGravity((numeric?Gravity.END:Gravity.START)|Gravity.TOP);
                cell.setPadding(ui.dp(12),ui.dp(9),ui.dp(12),ui.dp(9));
                cell.setTextIsSelectable(true);
                row.addView(cell);
            }
            grid.addView(row);
            View rule=new View(ui);
            rule.setBackgroundColor(ui.line);
            grid.addView(rule,new TableLayout.LayoutParams(-1,Math.max(1,ui.dp(1)/2)));
        }
        return grid;
    }

    private View table(Block b) {
        StringBuilder tsv=new StringBuilder();
        for (String[] r:b.rows) tsv.append(String.join("\t",r)).append('\n');
        LinearLayout box=ui.column();
        ui.surface(box,0,ui.radius,ui.line);
        box.setClipToOutline(true);
        LinearLayout bar=new LinearLayout(ui);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setPadding(ui.dp(12),0,ui.dp(2),0);
        bar.setBackgroundColor(ui.sub);
        TextView label=new TextView(ui);
        label.setText("Table");
        label.setTypeface(ui.mono);
        label.setTextSize(11);
        label.setTextColor(ui.muted);
        label.setIncludeFontPadding(false);
        label.setSingleLine(true);
        bar.addView(label,new LinearLayout.LayoutParams(0,-2,1));
        Button copy=ui.action(bar,"Copy",()->copy("Table",tsv.toString().trim()));
        Button expand=ui.action(bar,"Expand",()->inspect("Table",grid(b),new String[][]{{"Copy table",tsv.toString().trim()}}));
        for (Button x:new Button[]{copy,expand}) {
            x.setTextSize(12);
            x.setTextColor(ui.secondary);
            x.setMinHeight(ui.dp(40));
            x.setMinWidth(ui.dp(56));
            ui.pad(x,8,0);
        }
        copy.setContentDescription("Copy table");
        expand.setContentDescription("Expand table");
        box.addView(bar,-1,-2);
        HorizontalScrollView scroll=sideways(grid(b));
        scroll.setHorizontalFadingEdgeEnabled(true);
        scroll.setFadingEdgeLength(ui.dp(28));
        scroll.setFocusable(true);
        scroll.setContentDescription("Table, "+b.rows.size()+" rows");
        box.addView(scroll,-1,-2);
        return pad(box,0,8,0,8);
    }

    /** Draw `text` into `host`. Reuses the views of every block that has not changed since the last call. */
    void render(LinearLayout host,String text) {
        List<Block> now=blocks(text);
        @SuppressWarnings("unchecked") List<String> was=host.getTag()instanceof List?(List<String>)host.getTag():new ArrayList<>();
        int same=0;
        // The last block of a streaming answer may still grow, so it is never treated as settled.
        while (same<was.size() && same<now.size()-1 && was.get(same).equals(now.get(same).key())) same++;
        while (host.getChildCount()>same) host.removeViewAt(host.getChildCount()-1);
        List<String> keys=new ArrayList<>();
        for (int i=0;i<now.size();i++) {
            keys.add(now.get(i).key());
            if (i>=same) host.addView(view(now.get(i)),-1,-2);
        }
        host.setTag(keys);
    }
}
