package app.ragpdf;

import android.graphics.Rect;
import android.graphics.RectF;
import android.graphics.pdf.PdfRenderer;
import android.os.ParcelFileDescriptor;
import io.legere.pdfiumandroid.PdfDocument;
import io.legere.pdfiumandroid.PdfPage;
import io.legere.pdfiumandroid.PdfTextPage;
import io.legere.pdfiumandroid.PdfiumCore;
import java.io.DataOutputStream;
import java.io.IOException;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Android 14 text layer. Only loaded inside PdfWorker, with its read-only descriptor and watchdog. */
final class LegacyText {
    private static PdfDocument open(ParcelFileDescriptor file) throws IOException {
        ParcelFileDescriptor copy=file.dup();
        try {
            return new PdfiumCore().newDocument(copy);
        } catch (Exception e) {
            copy.close();
            throw new IOException(e);
        }
    }

    static void extract(ParcelFileDescriptor file,PdfRenderer renderer,DataOutputStream out) throws IOException {
        try (PdfDocument doc=open(file)) {
            if (doc.getPageCount()!=renderer.getPageCount()) throw new IOException();
            for (int i=0;i<doc.getPageCount();i++) {
                try (PdfRenderer.Page target=renderer.openPage(i); PdfPage page=doc.openPage(i);
                     PdfTextPage text=page.openTextPage()) {
                    String raw=characters(text);
                    Matcher lines=Pattern.compile("[^\\r\\n]{1,3000}").matcher(raw);
                    while (lines.find()) {
                        String line=lines.group().trim();
                        if (!line.isEmpty()) PdfWorker.passage(out,line,boxes(target,page,text,lines.start(),lines.end()));
                    }
                    out.writeBoolean(false);
                }
            }
        }
    }

    // PDFium's character indices can differ from offsets in its bulk UTF-16 export.
    private static String characters(PdfTextPage text) throws IOException {
        int n=text.textPageCountChars();
        if (n<0 || n>250000) throw new IOException();
        StringBuilder result=new StringBuilder(n);
        for (int i=0;i<n;i++) {
            char c=text.textPageGetUnicode(i);
            result.append(c==0?' ':c);
        }
        return result.toString();
    }

    static String find(ParcelFileDescriptor file,PdfRenderer.Page target,String query) throws IOException {
        if (query.isBlank()) return "";
        try (PdfDocument doc=open(file); PdfPage page=doc.openPage(target.getIndex());
             PdfTextPage text=page.openTextPage()) {
            String raw=characters(text);
            StringBuilder pattern=new StringBuilder();
            for (String word:query.trim().split("\\s+")) {
                if (pattern.length()>0) pattern.append("\\s+");
                pattern.append(Pattern.quote(word));
            }
            Matcher hits=Pattern.compile("(?<![\\p{L}\\p{N}])"+pattern+"(?![\\p{L}\\p{N}])",Pattern.CASE_INSENSITIVE|Pattern.UNICODE_CASE).matcher(raw);
            StringBuilder result=new StringBuilder();
            while (hits.find()) {
                if (result.length()>0) return "";
                String rects=boxes(target,page,text,hits.start(),hits.end());
                if (result.length()+rects.length()>12000) break;
                result.append(rects);
            }
            return result.toString();
        }
    }

    private static String boxes(PdfRenderer.Page target,PdfPage page,PdfTextPage text,int start,int end) {
        StringBuilder result=new StringBuilder();
        int count=text.textPageCountRects(start,end-start);
        if (count>500) return "";
        for (int i=0;i<count;i++) {
            RectF raw=text.textPageGetRect(i);
            if (raw==null) continue;
            // PDFium maps the page rotation, crop box and bottom-up PDF axes to the display.
            Rect r=page.mapRectToDevice(0,0,target.getWidth()*4,target.getHeight()*4,0,raw);
            r.sort();
            if (!r.intersect(0,0,target.getWidth()*4,target.getHeight()*4)) continue;
            result.append(r.left/4f+" "+r.top/4f+" "+r.right/4f+" "+r.bottom/4f+";");
            if (result.length()>12000) return "";
        }
        return result.toString();
    }
}
