package app.ragpdf;

import android.graphics.Typeface;
import android.text.SpannableStringBuilder;
import android.text.style.ForegroundColorSpan;
import android.text.style.StyleSpan;
import java.util.*;
import java.util.regex.*;

/** Light syntax colouring for code in answers. A port of frontend/src/product/chat/syntax.ts: it colours
 *  comments, strings, numbers and keywords with spans and never builds anything executable. */
final class Syntax {
    private Syntax() {}

    private static Set<String> words(String list) { return new HashSet<>(Arrays.asList(list.split(" "))); }

    private static final class Grammar {
        final Set<String> words; final String[] line; final String[] block; final String strings; final boolean fold,types,python;
        Grammar(String w,String[] l,String[] b,String s,boolean f,boolean t,boolean p) { words=words(w); line=l; block=b; strings=s; fold=f; types=t; python=p; }
    }

    private static final String C="if else for while do switch case break continue return function const let var class struct enum new delete this import export from default try catch finally "+
        "throw async await yield static public private protected void int float double char long short bool boolean string null true false undefined typeof instanceof interface type extends "+
        "implements package namespace using include define template typename auto fn mut pub impl trait match use mod go func defer chan range nil final abstract override readonly";
    private static final String PY="def class return if elif else for while in not and or is import from as with try except finally raise lambda yield pass break continue global nonlocal "+
        "assert del None True False async await self";
    private static final String SQL="select from where group by order having join left right inner outer on as and or not in is null insert into values update set delete create table drop "+
        "alter index limit offset distinct union all count sum avg min max case when then else end like between exists primary key foreign references with";
    private static final String SH="if then else fi for do done while case esac function in export echo cd ls git npm python pip sudo";

    private static final Grammar G_C=new Grammar(C,new String[]{"//"},new String[]{"/*","*/"},"\"'`",false,true,false);
    private static final Grammar G_PY=new Grammar(PY,new String[]{"#"},null,"\"'",false,true,true);
    private static final Grammar G_SQL=new Grammar(SQL,new String[]{"--"},new String[]{"/*","*/"},"\"'",true,false,false);
    private static final Grammar G_SH=new Grammar(SH,new String[]{"#"},null,"\"'",false,false,false);
    private static final Grammar G_JSON=new Grammar("true false null",new String[0],null,"\"",false,false,false);

    private static Grammar grammar(String language) {
        switch (language.trim().toLowerCase(Locale.ROOT)) {
            case "js": case "javascript": case "jsx": case "ts": case "typescript": case "tsx": case "java": case "c": case "cpp": case "c++": case "cs": case "csharp":
            case "go": case "rust": case "rs": case "kotlin": case "swift": case "php": case "dart": case "cuda": case "glsl": return G_C;
            case "python": case "py": case "ipython": case "r": case "julia": case "ruby": case "rb": return G_PY;
            case "sql": case "postgresql": case "mysql": case "sqlite": return G_SQL;
            case "bash": case "sh": case "shell": case "zsh": case "powershell": case "ps1": case "console": case "yaml": case "yml": case "toml": return G_SH;
            case "json": case "jsonc": return G_JSON;
            default: return null;
        }
    }

    private static final Pattern NUMBER=Pattern.compile("^(0x[0-9a-fA-F_]+|\\d[\\d_]*(\\.\\d+)?([eE][+-]?\\d+)?)");
    private static final Pattern WORD=Pattern.compile("^[A-Za-z_$][\\w$]*");

    static CharSequence highlight(String code,String language,Folio ui) {
        SpannableStringBuilder out=new SpannableStringBuilder(code);
        Grammar g=grammar(language);
        if (g==null || code.length()>60000) return out;
        int keyword=ui.olive,string=ui.dark?0xff7fd18b:0xff1f7a3a,number=ui.dark?0xffe0b060:0xff9a6a00,comment=ui.muted,type=ui.secondary;
        int i=0,n=code.length();
        while (i<n) {
            boolean handled=false;
            for (String m:g.line) if (code.startsWith(m,i)) {
                int end=code.indexOf('\n',i);
                if (end<0) end=n;
                comment(out,i,end,comment);
                i=end; handled=true; break;
            }
            if (handled) continue;
            if (g.block!=null && code.startsWith(g.block[0],i)) {
                int end=code.indexOf(g.block[1],i+g.block[0].length());
                end=end<0?n:end+g.block[1].length();
                comment(out,i,end,comment);
                i=end; continue;
            }
            char c=code.charAt(i);
            if (g.strings.indexOf(c)>=0) {
                boolean triple=g.python && (c=='"' || c=='\'') && code.startsWith(""+c+c+c,i);
                int j=i+(triple?3:1);
                while (j<n) {
                    if (code.charAt(j)=='\\') { j+=2; continue; }
                    if (triple?code.startsWith(""+c+c+c,j):code.charAt(j)==c || (code.charAt(j)=='\n' && c!='`')) break;
                    j++;
                }
                j=Math.min(n,triple?j+3:j<n && code.charAt(j)==c?j+1:j);
                out.setSpan(new ForegroundColorSpan(string),i,j,0);
                i=j; continue;
            }
            if (c>='0' && c<='9' && !(i>0 && (Character.isLetter(code.charAt(i-1)) || code.charAt(i-1)=='_'))) {
                Matcher m=NUMBER.matcher(code.substring(i,Math.min(n,i+40)));
                if (m.find()) { out.setSpan(new ForegroundColorSpan(number),i,i+m.end(),0); i+=m.end(); continue; }
            }
            if (Character.isLetter(c) || c=='_' || c=='$') {
                Matcher m=WORD.matcher(code.substring(i,Math.min(n,i+80)));
                String word=m.find()?m.group():String.valueOf(c);
                String key=g.fold?word.toLowerCase(Locale.ROOT):word;
                char after=i+word.length()<n?code.charAt(i+word.length()):0;
                if (g.words.contains(key)) { out.setSpan(new ForegroundColorSpan(keyword),i,i+word.length(),0); out.setSpan(new StyleSpan(Typeface.BOLD),i,i+word.length(),0); }
                else if (after!='(' && g.types && word.length()>1 && Character.isUpperCase(word.charAt(0)) && Character.isLowerCase(word.charAt(1)))
                    out.setSpan(new ForegroundColorSpan(type),i,i+word.length(),0);
                i+=word.length(); continue;
            }
            i++;
        }
        return out;
    }

    private static void comment(SpannableStringBuilder out,int from,int to,int color) {
        out.setSpan(new ForegroundColorSpan(color),from,to,0);
        out.setSpan(new StyleSpan(Typeface.ITALIC),from,to,0);
    }
}
