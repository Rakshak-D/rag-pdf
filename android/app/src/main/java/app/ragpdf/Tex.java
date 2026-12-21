package app.ragpdf;

import java.text.Normalizer;
import java.util.*;

/** A small, safe TeX subset read as Unicode text. A port of frontend/src/product/chat/mathParse.ts: the
 *  same vectors pass on both (see TexVectors in the instrumentation tests). It only ever builds plain
 *  text, so nothing a model writes can become markup. A command that is not supported is kept as its own
 *  source and reported, never dropped or guessed. */
final class Tex {
    private Tex() {}

    static final class Node {
        final String t;
        String v="",kind="";
        boolean upright,limits;
        List<Node> body,n,d,index,base,sup,sub;
        String left="",right="",env="";
        List<List<List<Node>>> rows;
        double em;
        Node(String type) { t=type; }
        static Node of(String type,String value) { Node x=new Node(type); x.v=value; return x; }
    }

    static final class Parsed {
        final List<Node> nodes;
        final List<String> unsupported;
        Parsed(List<Node> n,List<String> u) { nodes=n; unsupported=u; }
    }

    private static Map<String,String> map(String... pairs) {
        Map<String,String> m=new HashMap<>();
        for (int i=0;i+1<pairs.length;i+=2) m.put(pairs[i],pairs[i+1]);
        return m;
    }
    private static Set<String> set(String words) { return new HashSet<>(Arrays.asList(words.split(" "))); }

    private static final Map<String,String> GREEK=map("alpha","α","beta","β","gamma","γ","delta","δ","epsilon","ϵ","varepsilon","ε","zeta","ζ","eta","η",
        "theta","θ","vartheta","ϑ","iota","ι","kappa","κ","lambda","λ","mu","μ","nu","ν","xi","ξ","pi","π","varpi","ϖ","rho","ρ","varrho","ϱ","sigma","σ",
        "varsigma","ς","tau","τ","upsilon","υ","phi","ϕ","varphi","φ","chi","χ","psi","ψ","omega","ω","Gamma","Γ","Delta","Δ","Theta","Θ","Lambda","Λ",
        "Xi","Ξ","Pi","Π","Sigma","Σ","Upsilon","Υ","Phi","Φ","Psi","Ψ","Omega","Ω");
    private static final Map<String,String> ORD=map("infty","∞","partial","∂","nabla","∇","hbar","ℏ","ell","ℓ","emptyset","∅","varnothing","∅","forall","∀",
        "exists","∃","neg","¬","lnot","¬","angle","∠","prime","′","top","⊤","bot","⊥","aleph","ℵ","Re","ℜ","Im","ℑ","wp","℘","degree","°","dots","…",
        "ldots","…","cdots","⋯","vdots","⋮","ddots","⋱","imath","ı","jmath","ȷ","square","□","triangle","△","checkmark","✓","lVert","‖","rVert","‖","Vert","‖");
    private static final Map<String,String> BIN=map("pm","±","mp","∓","times","×","div","÷","cdot","·","ast","∗","star","⋆","circ","∘","bullet","•",
        "cup","∪","cap","∩","setminus","∖","wedge","∧","land","∧","vee","∨","lor","∨","oplus","⊕","ominus","⊖","otimes","⊗","oslash","⊘","odot","⊙",
        "dagger","†","uplus","⊎");
    private static final Map<String,String> REL=map("leq","≤","le","≤","geq","≥","ge","≥","neq","≠","ne","≠","approx","≈","equiv","≡","sim","∼",
        "simeq","≃","cong","≅","propto","∝","ll","≪","gg","≫","in","∈","notin","∉","ni","∋","subset","⊂","supset","⊃","subseteq","⊆","supseteq","⊇",
        "perp","⊥","parallel","∥","to","→","rightarrow","→","leftarrow","←","gets","←","leftrightarrow","↔","Rightarrow","⇒","Leftarrow","⇐",
        "Leftrightarrow","⇔","iff","⇔","implies","⇒","mapsto","↦","longrightarrow","⟶","longleftarrow","⟵","uparrow","↑","downarrow","↓",
        "rightleftharpoons","⇌","models","⊨","mid","∣","vdash","⊢","prec","≺","succ","≻","asymp","≍","doteq","≐");
    private static final Map<String,String> BIGOP=map("sum","∑","prod","∏","coprod","∐","int","∫","iint","∬","iiint","∭","oint","∮","bigcup","⋃",
        "bigcap","⋂","bigoplus","⨁","bigotimes","⨂","bigvee","⋁","bigwedge","⋀");
    private static final Set<String> NAMED=set("sin cos tan cot sec csc arcsin arccos arctan sinh cosh tanh log ln lg exp lim limsup liminf max min sup inf "+
        "arg det dim gcd deg ker hom Pr mod argmax argmin softmax tr rank diag");
    private static final Set<String> LIMITS=set("lim limsup liminf max min sup inf arg argmax argmin det gcd Pr");
    private static final Map<String,Double> SPACE=new HashMap<>();
    static {
        SPACE.put(",",.17); SPACE.put(":",.22); SPACE.put(";",.28); SPACE.put("!",-.17); SPACE.put(" ",.28);
        SPACE.put("quad",1.); SPACE.put("qquad",2.); SPACE.put("enspace",.5); SPACE.put("thinspace",.17);
    }
    private static final Set<String> FONTS=set("mathbf mathrm mathit mathsf mathtt mathcal mathbb mathfrak boldsymbol bm mathscr operatorname mathnormal");
    private static final Set<String> ACCENTS=set("hat bar overline vec dot ddot tilde widehat widetilde underline overrightarrow check breve acute grave");
    private static final Set<String> SIZES=set("big Big bigg Bigg bigl bigr Bigl Bigr biggl biggr Biggl Biggr displaystyle textstyle scriptstyle limits nolimits");
    private static final Map<String,String> DELIMS=map("(","(",")",")","[","[","]","]","|","|",".","","<","⟨",">","⟩","/","/","lbrace","{","rbrace","}",
        "{","{","}","}","langle","⟨","rangle","⟩","lceil","⌈","rceil","⌉","lfloor","⌊","rfloor","⌋","vert","|","Vert","‖","\\","\\");
    private static final Map<String,String[]> ENVS=new HashMap<>();
    static {
        String[][] e={{"matrix","",""},{"pmatrix","(",")"},{"bmatrix","[","]"},{"Bmatrix","{","}"},{"vmatrix","|","|"},{"Vmatrix","‖","‖"},
            {"cases","{",""},{"array","",""},{"align","",""},{"align*","",""},{"aligned","",""},{"split","",""},{"gather","",""},{"gather*","",""},
            {"equation","",""},{"equation*","",""},{"smallmatrix","",""}};
        for (String[] x:e) ENVS.put(x[0],new String[]{x[1],x[2]});
    }

    private static final int MAX_DEPTH=24, MAX_NODES=6000, MAX_SOURCE=4000;

    private static final class Token {
        final String k,v;
        boolean sp;
        Token(String kind,String value) { k=kind; v=value; }
    }

    private static List<Token> tokenize(String source) {
        List<Token> out=new ArrayList<>();
        int i=0;
        boolean space=false;
        while (i<source.length()) {
            char c=source.charAt(i);
            Token t=null;
            if (c=='\\') {
                int j=i+1;
                while (j<source.length() && Character.isLetter(source.charAt(j)) && source.charAt(j)<128) j++;
                if (j>i+1) {
                    if (j<source.length() && source.charAt(j)=='*') j++;
                    t=new Token("cmd",source.substring(i+1,j));
                    i=j;
                } else if (i+1<source.length()) {
                    char s=source.charAt(i+1);
                    t=s=='\\'?new Token("rowend","\\\\"):new Token("cmd",String.valueOf(s));
                    i+=2;
                } else { i++; continue; }
            } else if (c=='{') { t=new Token("open","{"); i++; }
            else if (c=='}') { t=new Token("close","}"); i++; }
            else if (c=='^') { t=new Token("sup","^"); i++; }
            else if (c=='_') { t=new Token("sub","_"); i++; }
            else if (c=='&') { t=new Token("amp","&"); i++; }
            else if (c=='%') { while (i<source.length() && source.charAt(i)!='\n') i++; continue; }
            else if (Character.isWhitespace(c)) { space=true; i++; continue; }
            else {
                int cp=source.codePointAt(i);
                t=new Token("char",new String(Character.toChars(cp)));
                i+=Character.charCount(cp);
            }
            if (space) t.sp=true;
            space=false;
            out.add(t);
        }
        return out;
    }

    private static final class Parser {
        int pos,nodes;
        final Set<String> unsupported=new LinkedHashSet<>();
        final List<Token> tokens;
        Parser(List<Token> t) { tokens=t; }

        Token peek() { return pos<tokens.size()?tokens.get(pos):null; }
        boolean peekIs(String k) { Token t=peek(); return t!=null && t.k.equals(k); }

        interface Stop { boolean at(Token t); }

        List<Node> sequence(int depth,Stop stop) {
            List<Node> out=new ArrayList<>();
            if (depth>MAX_DEPTH) { pos=tokens.size(); out.add(Node.of("raw","…")); return out; }
            for (;;) {
                Token t=peek();
                if (t==null || t.k.equals("close") || stop.at(t)) break;
                if (++nodes>MAX_NODES) { pos=tokens.size(); out.add(Node.of("raw","…")); break; }
                Node atom=atom(depth);
                if (atom!=null) out.add(scripts(atom,depth));
            }
            return out;
        }

        Node scripts(Node base,int depth) {
            List<Node> sup=null,sub=null;
            for (;;) {
                Token t=peek();
                if (t!=null && t.k.equals("sup") && sup==null) { pos++; sup=argument(depth); }
                else if (t!=null && t.k.equals("sub") && sub==null) { pos++; sub=argument(depth); }
                else break;
            }
            if (sup==null && sub==null) return base;
            Node s=new Node("scripts");
            s.base=new ArrayList<>(Collections.singletonList(base));
            s.sup=sup; s.sub=sub;
            return s;
        }

        List<Node> argument(int depth) {
            Token t=peek();
            if (t==null) return new ArrayList<>();
            if (t.k.equals("open")) {
                pos++;
                List<Node> body=sequence(depth+1,x->false);
                if (peekIs("close")) pos++;
                return body;
            }
            Node atom=atom(depth);
            List<Node> one=new ArrayList<>();
            if (atom!=null) one.add(atom);
            return one;
        }

        String rawOf(Token t) { return t.k.equals("cmd")?"\\"+t.v:t.k.equals("rowend")?"\\\\":t.v; }

        String literal() {
            Token t=peek();
            if (t==null) return "";
            if (t.k.equals("open")) {
                pos++;
                StringBuilder text=new StringBuilder();
                while (peek()!=null && !peekIs("close")) {
                    Token piece=tokens.get(pos);
                    if (piece.sp && text.length()>0) text.append(' ');
                    text.append(rawOf(piece));
                    pos++;
                }
                if (peekIs("close")) pos++;
                return text.toString();
            }
            pos++;
            return rawOf(t);
        }

        String delimiter() {
            Token t=peek();
            if (t==null) return "";
            pos++;
            if (t.k.equals("char")) return DELIMS.getOrDefault(t.v,t.v);
            if (t.k.equals("open")) return "{";
            if (t.k.equals("close")) return "}";
            if (t.k.equals("cmd")) return DELIMS.getOrDefault(t.v,"");
            return "";
        }

        Node atom(int depth) {
            Token t=peek();
            if (t==null) return null;
            pos++;
            switch (t.k) {
                case "open": {
                    Node g=new Node("group");
                    g.body=sequence(depth+1,x->false);
                    if (peekIs("close")) pos++;
                    return g;
                }
                case "close": return null;
                case "sup": case "sub": return Node.of("raw",t.v);
                case "amp": case "rowend": return null;
                case "char": return character(t.v);
                default: return command(t.v,depth);
            }
        }

        boolean digit(String s) { return s.length()==1 && s.charAt(0)>='0' && s.charAt(0)<='9'; }

        Node character(String c) {
            if (digit(c)) {
                StringBuilder digits=new StringBuilder(c);
                for (;;) {
                    Token next=peek();
                    if (next!=null && next.k.equals("char") && (digit(next.v) || next.v.equals("."))) {
                        Token after=pos+1<tokens.size()?tokens.get(pos+1):null;
                        if (next.v.equals(".") && !(after!=null && digit(after.v))) break;
                        digits.append(next.v); pos++;
                    } else break;
                }
                Node n=Node.of("ord",digits.toString()); n.upright=true;
                return n;
            }
            if (c.equals("+") || c.equals("-")) return Node.of("bin",c.equals("-")?"−":c);
            if (c.equals("=") || c.equals("<") || c.equals(">")) return Node.of("rel",c);
            if (c.equals("*")) return Node.of("bin","∗");
            if (c.equals(",") || c.equals(";")) return Node.of("punct",c);
            if (c.equals("'")) return Node.of("ord","′");
            if ("|()[]!?.:/".contains(c)) return Node.of("ord",c);
            if (c.equals("~")) { Node s=new Node("space"); s.em=.28; return s; }
            return Node.of("ord",c);
        }

        Node command(String name,int depth) {
            if (GREEK.containsKey(name)) return Node.of("ord",GREEK.get(name));
            if (ORD.containsKey(name)) return Node.of("ord",ORD.get(name));
            if (BIN.containsKey(name)) return Node.of("bin",BIN.get(name));
            if (REL.containsKey(name)) return Node.of("rel",REL.get(name));
            if (BIGOP.containsKey(name)) { Node o=Node.of("op",BIGOP.get(name)); o.limits=!name.contains("int"); return o; }
            if (NAMED.contains(name)) { Node o=Node.of("op",name); o.limits=LIMITS.contains(name); return o; }
            if (SPACE.containsKey(name)) { Node s=new Node("space"); s.em=SPACE.get(name); return s; }
            if (SIZES.contains(name)) return null;
            if (name.equals("frac") || name.equals("dfrac") || name.equals("tfrac") || name.equals("cfrac")) {
                Node f=new Node("frac");
                f.n=argument(depth+1); f.d=argument(depth+1);
                return f;
            }
            if (name.equals("binom") || name.equals("choose")) {
                Node f=new Node("frac");
                f.n=argument(depth+1); f.d=argument(depth+1);
                Node d=new Node("delim");
                d.left="("; d.right=")"; d.body=new ArrayList<>(Collections.singletonList(f));
                return d;
            }
            if (name.equals("sqrt")) {
                Node s=new Node("sqrt");
                Token t=peek();
                if (t!=null && t.k.equals("char") && t.v.equals("[")) {
                    pos++;
                    s.index=sequence(depth+1,x->x.k.equals("char") && x.v.equals("]"));
                    Token close=peek();
                    if (close!=null && close.v.equals("]")) pos++;
                }
                s.body=argument(depth+1);
                return s;
            }
            if (name.equals("text") || name.equals("mbox") || name.equals("textrm") || name.equals("textit") || name.equals("textbf") || name.equals("hbox"))
                return Node.of("text",literal());
            if (FONTS.contains(name)) {
                List<Node> body=argument(depth+1);
                if (name.equals("operatorname")) {
                    StringBuilder sb=new StringBuilder();
                    for (Node x:body) sb.append(linear(Collections.singletonList(x)));
                    Node o=Node.of("op",sb.toString());
                    return o;
                }
                Node f=new Node("font");
                f.kind=name.replace("math","").replace("boldsymbol","bf").replace("bm","bf");
                f.body=body;
                return f;
            }
            if (ACCENTS.contains(name)) { Node a=new Node("accent"); a.kind=name; a.body=argument(depth+1); return a; }
            if (name.equals("left")) {
                Node d=new Node("delim");
                d.left=delimiter();
                d.body=sequence(depth+1,x->x.k.equals("cmd") && x.v.equals("right"));
                Token t=peek();
                if (t!=null && t.k.equals("cmd") && t.v.equals("right")) { pos++; d.right=delimiter(); }
                return d;
            }
            if (name.equals("right")) return null;
            if (name.equals("begin")) return environment(depth);
            if (name.equals("end")) { literal(); return null; }
            if (name.equals("\\")) return null;
            if (name.equals("{") || name.equals("}") || name.equals("|") || name.equals("&") || name.equals("%") || name.equals("$") || name.equals("#") || name.equals("_"))
                return Node.of("ord",name.equals("|")?"‖":name);
            if (name.equals("tag") || name.equals("label") || name.equals("nonumber") || name.equals("notag")) {
                if (name.equals("tag") || name.equals("label")) literal();
                return null;
            }
            if (name.equals("color") || name.equals("textcolor")) {
                literal();
                if (name.equals("textcolor")) { Node g=new Node("group"); g.body=argument(depth+1); return g; }
                return null;
            }
            if (name.equals("stackrel") || name.equals("overset")) {
                Node s=new Node("scripts");
                s.sup=argument(depth+1); s.base=argument(depth+1);
                return s;
            }
            if (name.equals("underset")) {
                Node s=new Node("scripts");
                s.sub=argument(depth+1); s.base=argument(depth+1);
                return s;
            }
            if (name.equals("xrightarrow") || name.equals("xleftarrow")) {
                Node s=new Node("scripts");
                s.base=new ArrayList<>(Collections.singletonList(Node.of("rel",name.equals("xrightarrow")?"→":"←")));
                s.sup=argument(depth+1);
                return s;
            }
            unsupported.add("\\"+name);
            return Node.of("raw","\\"+name);
        }

        Node environment(int depth) {
            String env=literal();
            if (!ENVS.containsKey(env)) unsupported.add("\\begin{"+env+"}");
            if (env.equals("array") && peekIs("open")) literal();
            Node m=new Node("matrix");
            m.env=env;
            List<List<List<Node>>> rows=new ArrayList<>();
            List<Node> cell=new ArrayList<>();
            List<List<Node>> row=new ArrayList<>();
            for (;;) {
                Token t=peek();
                if (t==null) break;
                if (t.k.equals("cmd") && t.v.equals("end")) { pos++; literal(); break; }
                if (t.k.equals("amp")) { pos++; row.add(cell); cell=new ArrayList<>(); continue; }
                if (t.k.equals("rowend")) { pos++; row.add(cell); cell=new ArrayList<>(); rows.add(row); row=new ArrayList<>(); continue; }
                if (t.k.equals("close")) { pos++; continue; }
                if (++nodes>MAX_NODES || depth>MAX_DEPTH) { pos=tokens.size(); break; }
                Node atom=atom(depth+1);
                if (atom!=null) cell.add(scripts(atom,depth+1));
            }
            row.add(cell);
            rows.add(row);
            List<List<List<Node>>> kept=new ArrayList<>();
            for (List<List<Node>> r:rows) {
                boolean any=false;
                for (List<Node> c:r) if (!c.isEmpty()) any=true;
                if (any) kept.add(r);
            }
            m.rows=kept;
            return m;
        }
    }

    static Parsed parse(String source) {
        List<Token> tokens=tokenize(source.length()>MAX_SOURCE?source.substring(0,MAX_SOURCE):source);
        Parser parser=new Parser(tokens);
        List<Node> nodes=new ArrayList<>();
        while (parser.pos<tokens.size()) {
            nodes.addAll(parser.sequence(0,x->false));
            if (parser.pos<tokens.size()) parser.pos++;
        }
        return new Parsed(nodes,new ArrayList<>(parser.unsupported));
    }

    private static final Map<String,String> SUP=map("0","⁰","1","¹","2","²","3","³","4","⁴","5","⁵","6","⁶","7","⁷","8","⁸","9","⁹","+","⁺","−","⁻","-","⁻",
        "=","⁼","(","⁽",")","⁾","n","ⁿ","i","ⁱ","T","ᵀ","x","ˣ","y","ʸ","a","ᵃ","b","ᵇ","c","ᶜ","d","ᵈ","e","ᵉ","k","ᵏ","m","ᵐ","p","ᵖ","t","ᵗ","′","′");
    private static final Map<String,String> SUB=map("0","₀","1","₁","2","₂","3","₃","4","₄","5","₅","6","₆","7","₇","8","₈","9","₉","+","₊","−","₋","-","₋",
        "=","₌","(","₍",")","₎","a","ₐ","e","ₑ","h","ₕ","i","ᵢ","j","ⱼ","k","ₖ","l","ₗ","m","ₘ","n","ₙ","o","ₒ","p","ₚ","r","ᵣ","s","ₛ","t","ₜ","u","ᵤ","v","ᵥ","x","ₓ");
    private static final Map<String,String> BB=map("R","ℝ","N","ℕ","Z","ℤ","Q","ℚ","C","ℂ","P","ℙ","E","𝔼","H","ℍ","1","𝟙");
    private static final Map<String,String> CAL=map("L","ℒ","H","ℋ","F","ℱ","N","𝒩","O","𝒪","D","𝒟","S","𝒮","P","𝒫","R","ℛ","B","ℬ","E","ℰ","I","ℐ","M","ℳ","X","𝒳","Y","𝒴","Z","𝒵");
    private static final Map<String,String> COMBINING=map("hat","\u0302","widehat","\u0302","bar","\u0304","overline","\u0305","vec","\u20d7","overrightarrow","\u20d7",
        "dot","\u0307","ddot","\u0308","tilde","\u0303","widetilde","\u0303","underline","\u0332","check","\u030c","breve","\u0306","acute","\u0301","grave","\u0300");

    /** Letters of a blackboard, calligraphic or script alphabet as their Unicode forms, for native typesetting. */
    static String styled(String kind,String text) {
        Map<String,String> table=kind.equals("bb")?BB:kind.equals("cal") || kind.equals("scr")?CAL:null;
        if (table==null) return text;
        StringBuilder out=new StringBuilder();
        for (String c:chars(text)) out.append(table.getOrDefault(c,c));
        return out.toString();
    }
    /** The opening and closing delimiters an environment draws around its cells. */
    static String[] brackets(String env) { return ENVS.getOrDefault(env,new String[]{"",""}); }
    static boolean alignedEnv(String env) {
        return env.startsWith("align") || env.equals("aligned") || env.equals("split") || env.startsWith("gather") || env.startsWith("equation");
    }

    private static int count(String s) { return s.codePointCount(0,s.length()); }
    private static List<String> chars(String s) {
        List<String> out=new ArrayList<>();
        for (int i=0;i<s.length();) { int cp=s.codePointAt(i); out.add(new String(Character.toChars(cp))); i+=Character.charCount(cp); }
        return out;
    }

    private static String script(String text,Map<String,String> table,String mark) {
        if (text.isEmpty()) return "";
        List<String> cs=chars(text);
        boolean all=true;
        for (String c:cs) if (!table.containsKey(c)) { all=false; break; }
        if (all) { StringBuilder sb=new StringBuilder(); for (String c:cs) sb.append(table.get(c)); return sb.toString(); }
        return cs.size()==1?mark+text:mark+"("+text+")";
    }

    private static boolean simple(String text) {
        for (int i=0;i<text.length();) {
            int cp=text.codePointAt(i);
            if (!Character.isLetterOrDigit(cp) && cp!='.' && cp!='′') return false;
            i+=Character.charCount(cp);
        }
        return true;
    }
    private static String wrap(String text) {
        int n=count(text);
        return n<=1 || (simple(text) && n<=3)?text:"("+text+")";
    }

    private static String pad(String cell,int width) {
        StringBuilder sb=new StringBuilder(cell);
        for (int i=count(cell);i<width;i++) sb.append(' ');
        return sb.toString();
    }

    private static String gridText(List<List<String>> rows,String left,String right) {
        List<Integer> widths=new ArrayList<>();
        for (List<String> row:rows) for (int i=0;i<row.size();i++) {
            while (widths.size()<=i) widths.add(0);
            widths.set(i,Math.max(widths.get(i),count(row.get(i))));
        }
        List<String> lines=new ArrayList<>();
        for (List<String> row:rows) {
            StringBuilder sb=new StringBuilder();
            for (int i=0;i<row.size();i++) { if (i>0) sb.append("  "); sb.append(pad(row.get(i),widths.get(i))); }
            lines.add(sb.toString());
        }
        if (lines.size()==1) return (left.isEmpty()?"[":left)+lines.get(0)+(right.isEmpty()?"]":right);
        String[] top={left.equals("(")?"⎛":left.equals("[")?"⎡":left.equals("{")?"⎧":left.equals("|")?"│":left.equals("‖")?"║":"",
            left.equals("(")?"⎜":left.equals("[")?"⎢":left.equals("{")?"⎨":left.equals("|")?"│":left.equals("‖")?"║":"",
            left.equals("(")?"⎝":left.equals("[")?"⎣":left.equals("{")?"⎩":left.equals("|")?"│":left.equals("‖")?"║":""};
        String[] end={right.equals(")")?"⎞":right.equals("]")?"⎤":right.equals("}")?"⎫":right.equals("|")?"│":right.equals("‖")?"║":"",
            right.equals(")")?"⎟":right.equals("]")?"⎥":right.equals("}")?"⎬":right.equals("|")?"│":right.equals("‖")?"║":"",
            right.equals(")")?"⎠":right.equals("]")?"⎦":right.equals("}")?"⎭":right.equals("|")?"│":right.equals("‖")?"║":""};
        StringBuilder out=new StringBuilder();
        for (int i=0;i<lines.size();i++) {
            boolean first=i==0,last=i==lines.size()-1;
            String l=lines.size()==2 && left.equals("{")?(first?"⎧":"⎩"):first?top[0]:last?top[2]:top[1];
            String r=first?end[0]:last?end[2]:end[1];
            if (i>0) out.append('\n');
            out.append(l).append(l.isEmpty()?"":" ").append(lines.get(i)).append(r.isEmpty()?"":" ").append(r);
        }
        return out.toString();
    }

    private static String gapAfter(Node next) {
        if (next==null) return "";
        switch (next.t) { case "bin": case "rel": case "punct": case "space": case "delim": return ""; default: }
        if (next.t.equals("ord") && (next.v.equals("(") || next.v.equals("["))) return "";
        return " ";
    }

    private static boolean one(String t) { return t.equals("ord") || t.equals("op") || t.equals("text") || t.equals("frac") || t.equals("sqrt") || t.equals("group") || t.equals("font") || t.equals("accent"); }

    static String linear(List<Node> nodes) {
        StringBuilder out=new StringBuilder();
        for (int index=0;index<nodes.size();index++) {
            Node node=nodes.get(index);
            Node prev=index>0?nodes.get(index-1):null;
            switch (node.t) {
                case "ord": case "text": case "raw": out.append(node.v); break;
                case "bin": case "rel": out.append(' ').append(node.v).append(' '); break;
                case "punct": out.append(node.v).append(' '); break;
                case "op": {
                    boolean lead=prev!=null && !prev.t.equals("bin") && !prev.t.equals("rel") && !prev.t.equals("punct") && out.length()>0 && out.charAt(out.length()-1)!=' ';
                    out.append(lead?" ":"").append(node.v).append(gapAfter(index+1<nodes.size()?nodes.get(index+1):null));
                    break;
                }
                case "space": if (node.em>=.15) out.append(' '); break;
                case "group": out.append(linear(node.body)); break;
                case "font": {
                    String inner=linear(node.body);
                    Map<String,String> table=node.kind.equals("bb")?BB:node.kind.equals("cal") || node.kind.equals("scr")?CAL:null;
                    if (table==null) out.append(inner);
                    else for (String c:chars(inner)) out.append(table.getOrDefault(c,c));
                    break;
                }
                case "accent": {
                    String inner=linear(node.body);
                    String mark=COMBINING.getOrDefault(node.kind,"");
                    if (count(inner)==1) out.append(inner).append(mark);
                    else out.append(inner).append(node.kind.equals("overline") || node.kind.equals("bar")?"\u0305":mark);
                    break;
                }
                case "frac": out.append(wrap(linear(node.n))).append('/').append(wrap(linear(node.d))); break;
                case "sqrt": {
                    String body=linear(node.body);
                    String idx=node.index!=null?linear(node.index):"";
                    String head=idx.equals("3")?"∛":idx.equals("4")?"∜":!idx.isEmpty()?script(idx,SUP,"^")+"√":"√";
                    out.append(head).append(count(body)<=1 || simple(body)?body:"("+body+")");
                    break;
                }
                case "scripts": {
                    String base=linear(node.base);
                    String sup=node.sup!=null?script(linear(node.sup).replace(" ",""),SUP,"^"):"";
                    String sub=node.sub!=null?script(linear(node.sub).replace(" ",""),SUB,"_"):"";
                    Node next=index+1<nodes.size()?nodes.get(index+1):null;
                    boolean operator=node.base.size()==1 && node.base.get(0).t.equals("op");
                    boolean fallback=sup.startsWith("^") || sub.startsWith("_");
                    out.append(base).append(sub).append(sup).append(operator?gapAfter(next):fallback && next!=null && one(next.t)?" ":"");
                    break;
                }
                case "delim": out.append(node.left).append(linear(node.body)).append(node.right); break;
                case "matrix": {
                    String[] br=ENVS.getOrDefault(node.env,new String[]{"",""});
                    List<List<String>> rows=new ArrayList<>();
                    for (List<List<Node>> r:node.rows) {
                        List<String> cells=new ArrayList<>();
                        for (List<Node> c:r) cells.add(linear(c).trim());
                        rows.add(cells);
                    }
                    if (node.env.equals("cases")) {
                        List<List<String>> merged=new ArrayList<>();
                        for (List<String> r:rows) merged.add(new ArrayList<>(Collections.singletonList(String.join("   ",r))));
                        out.append(gridText(merged,"{",""));
                    } else if (node.env.startsWith("align") || node.env.equals("aligned") || node.env.equals("split") || node.env.startsWith("gather") || node.env.startsWith("equation")) {
                        List<String> lines=new ArrayList<>();
                        for (List<String> r:rows) lines.add(String.join(" ",r));
                        out.append(String.join("\n",lines));
                    } else out.append(gridText(rows,br[0],br[1]));
                    break;
                }
                default: break;
            }
        }
        String s=out.toString();
        if (!s.contains("\n")) s=s.replaceAll(" {2,}"," ");
        return s.replaceAll("^ +| +$","");
    }

    /** Math as readable Unicode text. */
    static String text(String source) { return Normalizer.normalize(linear(parse(source).nodes),Normalizer.Form.NFC); }
}
