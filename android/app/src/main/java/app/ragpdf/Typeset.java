package app.ragpdf;

import android.content.Context;
import android.graphics.*;
import android.text.style.ReplacementSpan;
import android.view.View;
import java.util.*;

/** Native mathematical typesetting. It lays out the tree that {@link Tex} parses (the same safe TeX subset the desktop
 *  renders) into boxes and draws them on a canvas: stacked fractions, raised and lowered scripts, radicals that grow
 *  with their content, brackets scaled to their height, big operators with limits, matrices and aligned equations.
 *  No WebView, no markup and no library: only glyphs and paths, so nothing a model writes can run, it works offline,
 *  and the text of every formula stays available (see {@link #view}) for TalkBack and for copying.
 *  What it does not do: automatic line breaking inside a formula (wide ones scroll or open full size), extensible
 *  braces over or under an expression, or any command {@link Tex} does not parse; those are drawn as their source. */
final class Typeset {
    private Typeset() {}

    static final int BOLD=1,UPRIGHT=2,SANS=4,MONO=8,ITALIC=16;
    private static final float AXIS=.26f;

    /** The look of the formula being laid out: size in pixels, font flags and colours. */
    static final class Look {
        final Folio ui;
        final float size;
        final boolean display;
        final int flags,depth;
        final String alphabet;
        Look(Folio u,float s,boolean d,int f,String a,int level) { ui=u; size=s; display=d; flags=f; alphabet=a; depth=level; }
        Look scale(float f,boolean disp) { return new Look(ui,size*f,disp,flags,alphabet,depth); }
        Look script() { return new Look(ui,size*(depth==0?.7f:.55f),false,flags,alphabet,depth+1); }
        Look with(int add,String a) { return new Look(ui,size,display,flags|add,a==null?alphabet:a,depth); }
        Look unset(int bits) { return new Look(ui,size,display,flags&~bits,alphabet,depth); }
        Paint paint(boolean italic) {
            Paint p=new Paint(Paint.ANTI_ALIAS_FLAG|Paint.SUBPIXEL_TEXT_FLAG);
            p.setTypeface((flags&MONO)!=0?ui.mono:(flags&SANS)!=0?ui.regular:ui.serif);
            p.setTextSize(size);
            p.setColor(ui.ink);
            if ((flags&BOLD)!=0) p.setFakeBoldText(true);
            if (italic) p.setTextSkewX(-.2f);
            return p;
        }
        Paint stroke(float width) {
            Paint p=new Paint(Paint.ANTI_ALIAS_FLAG);
            p.setStyle(Paint.Style.STROKE);
            p.setStrokeWidth(Math.max(1f,width));
            p.setStrokeCap(Paint.Cap.ROUND);
            p.setStrokeJoin(Paint.Join.ROUND);
            p.setColor(ui.ink);
            return p;
        }
    }

    /** Something with a width, a height above the baseline and a depth below it. */
    abstract static class Box {
        float w,asc,desc;
        abstract void draw(Canvas c,float x,float y);
    }

    private static final class Glyphs extends Box {
        final String s;
        final Paint p;
        final float shift;
        Glyphs(String text,Paint paint,float down) {
            s=text; p=paint; shift=down;
            Rect r=new Rect();
            p.getTextBounds(text,0,text.length(),r);
            w=p.measureText(text)+(p.getTextSkewX()!=0?p.getTextSize()*.05f:0);
            asc=Math.max(0,-r.top-down);
            desc=Math.max(0,r.bottom+down);
        }
        @Override void draw(Canvas c,float x,float y) { c.drawText(s,x,y+shift,p); }
    }

    private static final class Gap extends Box {
        Gap(float width) { w=width; }
        @Override void draw(Canvas c,float x,float y) {}
    }

    private static final class Row extends Box {
        final List<Box> kids=new ArrayList<>();
        final List<Float> at=new ArrayList<>();
        void add(Box b,float gap) {
            w+=gap;
            kids.add(b); at.add(w);
            w+=b.w;
            asc=Math.max(asc,b.asc); desc=Math.max(desc,b.desc);
        }
        @Override void draw(Canvas c,float x,float y) { for (int i=0;i<kids.size();i++) kids.get(i).draw(c,x+at.get(i),y); }
    }

    private static final class Raw extends Box {
        final String s;
        final Paint p;
        final Paint back;
        Raw(Look look,String text) {
            s=text;
            p=look.paint(false);
            p.setTypeface(look.ui.mono);
            p.setTextSize(look.size*.8f);
            p.setColor(look.ui.secondary);
            back=new Paint(Paint.ANTI_ALIAS_FLAG);
            back.setColor(look.ui.tint);
            w=p.measureText(text)+look.size*.3f;
            asc=look.size*.75f; desc=look.size*.25f;
        }
        @Override void draw(Canvas c,float x,float y) {
            float pad=p.getTextSize()*.18f;
            c.drawRoundRect(x,y-asc,x+w,y+desc,pad,pad,back);
            c.drawText(s,x+pad*1.2f,y,p);
        }
    }

    private static final class Frac extends Box {
        final Box n,d;
        final float bar,gap,axis;
        final Paint line;
        Frac(Look look,Box num,Box den) {
            n=num; d=den;
            bar=Math.max(1f,look.size*.055f);
            gap=look.size*(look.display?.2f:.14f);
            axis=look.size*AXIS;
            line=look.stroke(bar);
            line.setStrokeCap(Paint.Cap.BUTT);
            w=Math.max(n.w,d.w)+look.size*.28f;
            asc=axis+bar/2+gap+n.desc+n.asc;
            desc=-axis+bar/2+gap+d.asc+d.desc;
        }
        @Override void draw(Canvas c,float x,float y) {
            c.drawLine(x+w*.02f,y-axis,x+w*.98f,y-axis,line);
            n.draw(c,x+(w-n.w)/2,y-axis-bar/2-gap-n.desc);
            d.draw(c,x+(w-d.w)/2,y-axis+bar/2+gap+d.asc);
        }
    }

    private static final class Radical extends Box {
        final Box body,index;
        final float lead,thick,pad,height;
        final Paint line;
        Radical(Look look,Box inner,Box idx) {
            body=inner; index=idx;
            thick=Math.max(1f,look.size*.05f);
            pad=look.size*.14f;
            height=inner.asc+inner.desc+pad+thick;
            lead=look.size*(.55f+Math.min(.25f,height/look.size*.06f));
            float over=idx==null?0:Math.max(0,idx.w-lead*.55f);
            w=over+lead+inner.w+look.size*.12f;
            asc=inner.asc+pad+thick;
            desc=inner.desc;
            line=look.stroke(thick);
            line.setStrokeCap(Paint.Cap.BUTT);
        }
        @Override void draw(Canvas c,float x,float y) {
            float over=index==null?0:Math.max(0,index.w-lead*.55f);
            float left=x+over,top=y-body.asc-pad-thick/2,bottom=y+body.desc;
            float h=bottom-top;
            Path path=new Path();
            path.moveTo(left,top+h*.62f);
            path.lineTo(left+lead*.2f,top+h*.54f);
            path.lineTo(left+lead*.46f,bottom);
            path.lineTo(left+lead,top);
            path.lineTo(left+lead+body.w+pad*.9f,top);
            c.drawPath(path,line);
            body.draw(c,left+lead,y);
            if (index!=null) index.draw(c,x,top+h*.5f-index.desc);
        }
    }

    private static final class Scripts extends Box {
        final Box base,up,down;
        final float upBy,downBy,gap;
        Scripts(Look look,Box b,Box sup,Box sub) {
            base=b; up=sup; down=sub;
            float size=look.size,small=size*.7f;
            float u=0,d=0;
            if (sup!=null) u=Math.max(Math.max(size*.38f,b.asc-.386f*small),sup.desc+size*.12f);
            if (sub!=null) d=Math.max(Math.max(size*.16f,b.desc+.06f*small),sub.asc-size*.36f);
            if (sup!=null && sub!=null) {
                float need=size*.2f-((u-sup.desc)-(-d+sub.asc));
                if (need>0) { u+=need/2; d+=need/2; }
            }
            upBy=u; downBy=d;
            gap=size*.04f;
            w=b.w+Math.max(sup==null?0:sup.w,sub==null?0:sub.w)+gap;
            asc=Math.max(b.asc,sup==null?0:u+sup.asc);
            desc=Math.max(b.desc,sub==null?0:d+sub.desc);
        }
        @Override void draw(Canvas c,float x,float y) {
            base.draw(c,x,y);
            if (up!=null) up.draw(c,x+base.w+gap,y-upBy);
            if (down!=null) down.draw(c,x+base.w+gap,y+downBy);
        }
    }

    private static final class Limits extends Box {
        final Box base,over,under;
        final float lift,drop;
        Limits(Look look,Box b,Box top,Box bottom) {
            base=b; over=top; under=bottom;
            float gap=look.size*.12f;
            lift=top==null?0:b.asc+gap+top.desc;
            drop=bottom==null?0:b.desc+gap+bottom.asc;
            w=Math.max(b.w,Math.max(top==null?0:top.w,bottom==null?0:bottom.w));
            asc=Math.max(b.asc,top==null?0:lift+top.asc);
            desc=Math.max(b.desc,bottom==null?0:drop+bottom.desc);
        }
        @Override void draw(Canvas c,float x,float y) {
            base.draw(c,x+(w-base.w)/2,y);
            if (over!=null) over.draw(c,x+(w-over.w)/2,y-lift);
            if (under!=null) under.draw(c,x+(w-under.w)/2,y+drop);
        }
    }

    private static final class Accent extends Box {
        final Box inner;
        final String kind;
        final Paint line;
        final float rise,size;
        final boolean below;
        Accent(Look look,Box b,String type) {
            inner=b; kind=type; size=look.size;
            below=type.equals("underline");
            line=look.stroke(Math.max(1f,look.size*.05f));
            rise=below?0:look.size*(type.equals("overline") || type.equals("bar")?.12f:.2f);
            w=b.w;
            asc=below?b.asc:Math.max(b.asc,0)+rise+size*.1f;
            desc=below?b.desc+size*.18f:b.desc;
        }
        @Override void draw(Canvas c,float x,float y) {
            inner.draw(c,x,y);
            float top=y-inner.asc-size*.1f,mid=x+w/2+(w<size*.9f?size*.05f:0),half=Math.min(w,size*.9f)/2;
            switch (kind) {
                case "underline": c.drawLine(x,y+inner.desc+size*.1f,x+w,y+inner.desc+size*.1f,line); break;
                case "overline": c.drawLine(x,top,x+w,top,line); break;
                case "bar": c.drawLine(x+w*.12f,top,x+w*.9f,top,line); break;
                case "hat": case "widehat": {
                    float spread=Math.min(w/2,size*(kind.equals("hat")?.28f:.6f)),lift=size*.14f;
                    Path p=new Path();
                    p.moveTo(mid-spread,top);
                    p.lineTo(mid,top-lift);
                    p.lineTo(mid+spread,top);
                    c.drawPath(p,line);
                    break;
                }
                case "vec": case "overrightarrow": {
                    float x0=kind.equals("vec")?mid-half:x,x1=kind.equals("vec")?mid+half:x+w,head=size*.12f;
                    c.drawLine(x0,top,x1,top,line);
                    Path p=new Path();
                    p.moveTo(x1-head,top-head*.8f); p.lineTo(x1,top); p.lineTo(x1-head,top+head*.8f);
                    c.drawPath(p,line);
                    break;
                }
                case "tilde": case "widetilde": {
                    float spread=Math.min(w/2,size*(kind.equals("tilde")?.28f:.6f)),amp=size*.06f;
                    Path p=new Path();
                    p.moveTo(mid-spread,top);
                    p.cubicTo(mid-spread*.5f,top-amp*2.6f,mid-spread*.1f,top-amp*2.2f,mid,top-amp*.6f);
                    p.cubicTo(mid+spread*.2f,top+amp,mid+spread*.5f,top+amp*1.4f,mid+spread,top-amp*1.2f);
                    c.drawPath(p,line);
                    break;
                }
                case "dot": case "ddot": {
                    Paint dot=new Paint(Paint.ANTI_ALIAS_FLAG);
                    dot.setColor(line.getColor());
                    float r=size*.045f;
                    if (kind.equals("dot")) c.drawCircle(mid,top-r,r,dot);
                    else { c.drawCircle(mid-size*.09f,top-r,r,dot); c.drawCircle(mid+size*.09f,top-r,r,dot); }
                    break;
                }
                default: {
                    // check, breve, acute, grave: a short stroke in the shape of the mark.
                    Path p=new Path();
                    float s=size*.12f;
                    if (kind.equals("check")) { p.moveTo(mid-s,top-s); p.lineTo(mid,top); p.lineTo(mid+s,top-s); }
                    else if (kind.equals("breve")) { p.moveTo(mid-s,top-s); p.quadTo(mid,top+s*.6f,mid+s,top-s); }
                    else if (kind.equals("acute")) { p.moveTo(mid-s*.4f,top); p.lineTo(mid+s*.5f,top-s*1.2f); }
                    else { p.moveTo(mid+s*.4f,top); p.lineTo(mid-s*.5f,top-s*1.2f); }
                    c.drawPath(p,line);
                }
            }
        }
    }

    /** A delimiter drawn to a given height. Short ones are ordinary glyphs; tall ones are strokes. */
    private static void bracket(Canvas c,Look look,String d,float x,float w,float top,float bottom,boolean left) {
        if (d.isEmpty()) return;
        Paint line=look.stroke(Math.max(1f,look.size*.055f));
        float mid=(top+bottom)/2,h=bottom-top,inset=w*.25f,near=left?x+w-inset:x+inset,far=left?x+inset:x+w-inset;
        float edge=left?x+w*.35f:x+w*.65f;
        Path p=new Path();
        switch (d) {
            case "(": case ")": {
                // A typographic parenthesis: thick in the middle, tapering to both ends, filled rather than stroked.
                float t=Math.max(look.size*.075f,h*.014f),bulge=Math.min(w*.62f,Math.max(w*.4f,h*.12f));
                float a=left?x+w-inset:x+inset,s=left?-1:1,outer=a+s*bulge*1.33f,inner=a+s*(bulge*1.33f-t*1.5f);
                Path fill=new Path();
                fill.moveTo(a,top);
                fill.cubicTo(outer,top+h*.22f,outer,bottom-h*.22f,a,bottom);
                fill.cubicTo(inner,bottom-h*.22f,inner,top+h*.22f,a,top);
                fill.close();
                Paint solid=new Paint(Paint.ANTI_ALIAS_FLAG);
                solid.setColor(line.getColor());
                c.drawPath(fill,solid);
                return;
            }
            case "[": case "]": p.moveTo(near,top); p.lineTo(far,top); p.lineTo(far,bottom); p.lineTo(near,bottom); break;
            case "⌈": p.moveTo(far+(left?w*.25f:-w*.25f),top); p.lineTo(far,top); p.lineTo(far,bottom); break;
            case "⌉": p.moveTo(far+(left?w*.25f:-w*.25f),top); p.lineTo(far,top); p.lineTo(far,bottom); break;
            case "⌊": case "⌋": p.moveTo(far,top); p.lineTo(far,bottom); p.lineTo(far+(left?w*.25f:-w*.25f),bottom); break;
            case "{": case "}": {
                float spine=left?x+w*.55f:x+w*.45f,tip=left?x+w*.15f:x+w*.85f,end=left?x+w*.9f:x+w*.1f;
                p.moveTo(end,top);
                p.quadTo(spine,top,spine,top+h*.12f);
                p.lineTo(spine,mid-h*.1f);
                p.quadTo(spine,mid,tip,mid);
                p.quadTo(spine,mid,spine,mid+h*.1f);
                p.lineTo(spine,bottom-h*.12f);
                p.quadTo(spine,bottom,end,bottom);
                break;
            }
            case "|": p.moveTo(edge,top); p.lineTo(edge,bottom); break;
            case "‖": {
                float gap=w*.2f;
                p.moveTo(edge-gap,top); p.lineTo(edge-gap,bottom);
                p.moveTo(edge+gap,top); p.lineTo(edge+gap,bottom);
                break;
            }
            case "⟨": case "⟩": {
                float tip=left?x+w*.2f:x+w*.8f,base=left?x+w*.85f:x+w*.15f;
                p.moveTo(base,top); p.lineTo(tip,mid); p.lineTo(base,bottom);
                break;
            }
            default: return;
        }
        c.drawPath(p,line);
    }

    private static float bracketWidth(Look look,String d,float height) {
        if (d.isEmpty()) return 0;
        float base=look.size*(d.equals("|")?.26f:d.equals("‖")?.4f:.36f);
        return base+Math.min(look.size*.3f,Math.max(0,height-look.size*1.2f)*.06f);
    }

    private static final class Fenced extends Box {
        final Box body;
        final String open,close;
        final float lw,rw,top,bottom,gap;
        final Look look;
        Fenced(Look l,Box b,String left,String right) {
            look=l; body=b; open=left; close=right;
            float axis=l.size*AXIS;
            float half=Math.max(b.asc-axis,b.desc+axis)+l.size*.08f;
            half=Math.max(half,l.size*.56f);
            top=-(axis+half); bottom=-(axis-half);
            float h=bottom-top;
            lw=bracketWidth(l,left,h); rw=bracketWidth(l,right,h);
            gap=l.size*.08f;
            w=gap+lw+gap+b.w+gap+rw+gap;
            asc=Math.max(b.asc,-top); desc=Math.max(b.desc,bottom);
        }
        @Override void draw(Canvas c,float x,float y) {
            bracket(c,look,open,x+gap,lw,y+top,y+bottom,true);
            body.draw(c,x+gap+lw+gap,y);
            bracket(c,look,close,x+gap+lw+gap+body.w+gap,rw,y+top,y+bottom,false);
        }
    }

    private static final class Grid extends Box {
        final List<List<Box>> cells;
        final float[] widths,rowAsc,rowDesc,left;
        final float rowGap;
        final String align;
        final float inner;
        Grid(Look look,List<List<Box>> rows,String alignment,float[] colGap) {
            cells=rows; align=alignment;
            int cols=0;
            for (List<Box> r:rows) cols=Math.max(cols,r.size());
            widths=new float[cols]; rowAsc=new float[rows.size()]; rowDesc=new float[rows.size()];
            for (int r=0;r<rows.size();r++) for (int c=0;c<rows.get(r).size();c++) {
                Box b=rows.get(r).get(c);
                widths[c]=Math.max(widths[c],b.w);
                rowAsc[r]=Math.max(rowAsc[r],b.asc);
                rowDesc[r]=Math.max(rowDesc[r],b.desc);
            }
            left=new float[cols];
            float x=0;
            for (int c=0;c<cols;c++) { left[c]=x; x+=widths[c]+(c<cols-1?colGap[Math.min(c,colGap.length-1)]:0); }
            inner=x;
            rowGap=look.size*.42f;
            float h=0;
            for (int r=0;r<rows.size();r++) h+=rowAsc[r]+rowDesc[r]+(r>0?rowGap:0);
            float axis=look.size*AXIS;
            w=inner; asc=h/2+axis; desc=h/2-axis;
        }
        @Override void draw(Canvas c,float x,float y) {
            float cursor=y-asc;
            for (int r=0;r<cells.size();r++) {
                cursor+=rowAsc[r];
                for (int col=0;col<cells.get(r).size();col++) {
                    Box b=cells.get(r).get(col);
                    char a=align.charAt(Math.min(col,align.length()-1));
                    float dx=a=='r'?widths[col]-b.w:a=='l'?0:(widths[col]-b.w)/2;
                    b.draw(c,x+left[col]+dx,cursor);
                }
                cursor+=rowDesc[r]+rowGap;
            }
        }
    }

    // ----- layout -----

    private static final String BIG="∑∏∐∫∬∭∮⋃⋂⨁⨂⋁⋀";

    static Box layout(Look look,List<Tex.Node> nodes) {
        Row row=new Row();
        String before=null;
        boolean binary=false;
        for (int i=0;i<nodes.size();i++) {
            Tex.Node n=nodes.get(i);
            if (n.t.equals("space")) { row.add(new Gap((float)(n.em*look.size)),0); continue; }
            String kind=kindOf(n);
            float gap=0;
            boolean thisBinary=false;
            if (kind.equals("bin")) {
                thisBinary=before!=null && !before.equals("bin") && !before.equals("rel") && !before.equals("punct") && !before.equals("open");
                if (thisBinary) gap=.22f;
            } else if (kind.equals("rel")) { if (before!=null) gap=.28f; }
            else if (before!=null) {
                if (before.equals("bin") && binary) gap=.22f;
                else if (before.equals("rel")) gap=.28f;
                else if (before.equals("punct")) gap=.17f;
                else if (n.t.equals("delim") && before.equals("op")) gap=.24f;
                else if (before.equals("op") || kind.equals("op")) gap=kind.equals("open") || (n.t.equals("ord") && (n.v.equals("(") || n.v.equals("["))) ? 0 : .17f;
            }
            if (kind.equals("op") && before!=null && (before.equals("bin") || before.equals("rel"))) gap=0;
            row.add(box(look,n),gap*look.size*(look.depth>0?.6f:1));
            before=kind.equals("ord") && (n.t.equals("ord") && (n.v.equals("(") || n.v.equals("[")))?"open":kind;
            binary=thisBinary;
        }
        if (row.kids.isEmpty()) { row.asc=look.size*.5f; row.desc=0; }
        return row;
    }

    private static String kindOf(Tex.Node n) {
        switch (n.t) {
            case "bin": case "rel": case "punct": case "op": return n.t;
            case "scripts": return n.base!=null && n.base.size()==1?kindOf(n.base.get(0)):"ord";
            default: return "ord";
        }
    }

    private static boolean italic(Look look,Tex.Node n) {
        if ((look.flags&UPRIGHT)!=0 && (look.flags&ITALIC)==0) return false;
        if (n.upright || n.v.codePointCount(0,n.v.length())!=1) return false;
        int cp=n.v.codePointAt(0);
        if (!Character.isLetter(cp)) return false;
        return !(cp>=0x0370 && cp<=0x03FF && Character.isUpperCase(cp)) && (look.flags&BOLD)==0 || (look.flags&ITALIC)!=0;
    }

    private static Box glyph(Look look,String text,boolean italic) {
        return new Glyphs(text,look.paint(italic),0);
    }

    private static Box box(Look look,Tex.Node n) {
        switch (n.t) {
            case "ord": {
                String v=look.alphabet==null?n.v:Tex.styled(look.alphabet,n.v);
                return glyph(look,v,italic(look,n) && look.alphabet==null);
            }
            case "bin": case "rel": case "punct": return glyph(look,n.v,false);
            case "text": return glyph(look.with(UPRIGHT,null).unset(ITALIC),n.v,false);
            case "raw": return new Raw(look,n.v);
            case "group": return layout(look,n.body==null?new ArrayList<>():n.body);
            case "font": {
                Look inner=look;
                switch (n.kind) {
                    case "bf": inner=look.with(BOLD|UPRIGHT,null); break;
                    case "rm": case "normal": inner=look.with(UPRIGHT,null); break;
                    case "it": inner=look.with(ITALIC,null); break;
                    case "sf": inner=look.with(SANS|UPRIGHT,null); break;
                    case "tt": inner=look.with(MONO|UPRIGHT,null); break;
                    case "bb": case "cal": case "scr": case "frak": inner=look.with(UPRIGHT,n.kind); break;
                    default: break;
                }
                return layout(inner,n.body==null?new ArrayList<>():n.body);
            }
            case "op": {
                boolean big=n.v.length()>=1 && BIG.contains(n.v.substring(0,1));
                if (!big) return glyph(look.with(UPRIGHT,null),n.v,false);
                boolean integral="∫∬∭∮".contains(n.v.substring(0,1));
                float scale=look.display?(integral?1.5f:1.35f):1f;
                Paint p=look.paint(false);
                p.setTextSize(look.size*scale);
                if (integral) p.setTextSkewX(-.12f);
                Rect r=new Rect();
                p.getTextBounds(n.v,0,n.v.length(),r);
                float center=(-r.top-r.bottom)/2f,shift=center-look.size*AXIS;
                return new Glyphs(n.v,p,shift);
            }
            case "accent": {
                Box inner=layout(look,n.body==null?new ArrayList<>():n.body);
                return new Accent(look,inner,n.kind);
            }
            case "frac": {
                Look part=look.display?look.scale(.92f,false):look.scale(.78f,false);
                return new Frac(look,layout(part,n.n==null?new ArrayList<>():n.n),layout(part,n.d==null?new ArrayList<>():n.d));
            }
            case "sqrt": {
                Box body=layout(look.scale(1,false),n.body==null?new ArrayList<>():n.body);
                Box index=n.index==null?null:layout(look.script().scale(.9f,false),n.index);
                return new Radical(look,body,index);
            }
            case "delim": return new Fenced(look,layout(look,n.body==null?new ArrayList<>():n.body),n.left,n.right);
            case "scripts": return scripts(look,n);
            case "matrix": return matrix(look,n);
            default: return new Gap(0);
        }
    }

    private static Box scripts(Look look,Tex.Node n) {
        Box base=layout(look,n.base==null?new ArrayList<>():n.base);
        Look small=look.script();
        Box up=n.sup==null?null:layout(small,n.sup),down=n.sub==null?null:layout(small,n.sub);
        Tex.Node first=n.base!=null && n.base.size()==1?n.base.get(0):null;
        boolean limits=first!=null && first.t.equals("op") && look.display && (first.limits || BIG.contains(first.v.substring(0,1)) && !"∫∬∭∮".contains(first.v.substring(0,1)));
        if (limits) return new Limits(look,base,up,down);
        return new Scripts(look,base,up,down);
    }

    private static Box matrix(Look look,Tex.Node n) {
        List<List<Box>> rows=new ArrayList<>();
        boolean aligned=Tex.alignedEnv(n.env),cases=n.env.equals("cases");
        Look cell=look.scale(1,false);
        for (List<List<Tex.Node>> r:n.rows) {
            List<Box> boxes=new ArrayList<>();
            for (int c=0;c<r.size();c++) {
                List<Tex.Node> part=r.get(c);
                Box b=layout(cell,part);
                // After the alignment point a leading relation or sign keeps its space: "&= x" reads "a = x".
                if (aligned && c%2==1 && !part.isEmpty() && (part.get(0).t.equals("rel") || part.get(0).t.equals("bin"))) {
                    Row padded=new Row();
                    padded.add(b,look.size*(part.get(0).t.equals("rel")?.28f:.22f));
                    b=padded;
                }
                boxes.add(b);
            }
            rows.add(boxes);
        }
        String align=aligned?"rl":cases?"ll":"c";
        float[] gap=aligned?new float[]{0,look.size*2f}:new float[]{look.size*(cases?.9f:1.0f)};
        Box grid=new Grid(look,rows,align,gap);
        String[] br=Tex.brackets(n.env);
        if (br[0].isEmpty() && br[1].isEmpty()) return grid;
        return new Fenced(look,grid,br[0],br[1]);
    }

    // ----- views -----

    /** A formula as a view: its size is the formula's own, so a wide one scrolls inside a HorizontalScrollView. */
    static final class MathView extends View {
        final Box box;
        final String source,plain;
        final int pad;
        MathView(Context context,Box root,String tex,String text,int padding) {
            super(context);
            box=root; source=tex; plain=text; pad=padding;
            setContentDescription(text);
            setFocusable(true);
        }
        @Override protected void onMeasure(int w,int h) {
            setMeasuredDimension((int)Math.ceil(box.w)+2*pad,(int)Math.ceil(box.asc+box.desc)+2*pad);
        }
        @Override protected void onDraw(Canvas c) { box.draw(c,pad,pad+box.asc); }
    }

    /** The formula typeset at `sizePx`. Null when `source` cannot be read at all. */
    static MathView view(Folio ui,String source,float sizePx,boolean display) { return view(ui,source,sizePx,display,0); }

    /** As above, but never wider than `fit` pixels when it can be made to fit by shrinking up to 40%; beyond that it
     *  keeps a readable size and scrolls. `fit` of 0 keeps the requested size. */
    static MathView view(Folio ui,String source,float sizePx,boolean display,float fit) {
        Tex.Parsed parsed=Tex.parse(source);
        if (parsed.nodes.isEmpty()) return null;
        int pad=ui.dp(6);
        Box root=layout(new Look(ui,sizePx,display,0,null,0),parsed.nodes);
        if (fit>0 && root.w+2*pad>fit) {
            float scaled=Math.max(sizePx*.6f,sizePx*(fit-2*pad)/root.w);
            root=layout(new Look(ui,scaled,display,0,null,0),parsed.nodes);
        }
        return new MathView(ui,root,source.trim(),Tex.text(source),pad);
    }

    /** Inline math that needs real layout (a fraction, root, sum, matrix...) as a span drawn in the line of text.
     *  Simple expressions return null and stay as ordinary Unicode text, which wraps and reads naturally. */
    static ReplacementSpan inline(Folio ui,String source,float sizePx) {
        Tex.Parsed parsed=Tex.parse(source);
        String plain=Tex.text(source);
        // ^ or _ left in the text means a script Unicode cannot express (a superscript of (l+1), say): lay it out.
        if (parsed.nodes.isEmpty() || !(needsLayout(parsed.nodes) || plain.indexOf('^')>=0 || plain.indexOf('_')>=0)) return null;
        Box root=layout(new Look(ui,sizePx,false,0,null,0),parsed.nodes);
        return new ReplacementSpan() {
            @Override public int getSize(Paint paint,CharSequence text,int start,int end,Paint.FontMetricsInt fm) {
                if (fm!=null) {
                    fm.ascent=Math.min(fm.ascent,-(int)Math.ceil(root.asc));
                    fm.descent=Math.max(fm.descent,(int)Math.ceil(root.desc));
                    fm.top=Math.min(fm.top,fm.ascent);
                    fm.bottom=Math.max(fm.bottom,fm.descent);
                }
                return (int)Math.ceil(root.w);
            }
            @Override public void draw(Canvas c,CharSequence text,int start,int end,float x,int top,int y,int bottom,Paint paint) {
                root.draw(c,x,y);
            }
        };
    }

    private static boolean needsLayout(List<Tex.Node> nodes) {
        for (Tex.Node n:nodes) {
            switch (n.t) {
                case "frac": case "sqrt": case "matrix": case "delim": case "accent": return true;
                case "op": if (BIG.contains(n.v.substring(0,1))) return true; break;
                case "scripts":
                    if (n.base!=null && needsLayout(n.base)) return true;
                    if (n.sup!=null && needsLayout(n.sup)) return true;
                    if (n.sub!=null && needsLayout(n.sub)) return true;
                    break;
                case "group": case "font": if (n.body!=null && needsLayout(n.body)) return true; break;
                default: break;
            }
        }
        return false;
    }
}
