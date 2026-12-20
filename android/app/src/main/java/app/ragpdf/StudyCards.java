package app.ragpdf;

import java.util.regex.*;

/** Local cloze prompts preserve the original answer verbatim and never infer missing facts. */
final class StudyCards {
    private static final Pattern TERM=Pattern.compile("\\b(?:\\d+(?:[.,]\\d+)?|[\\p{L}]{5,})\\b");
    static String blank(String text) {
        String sentence=text.replaceAll("\\s+"," ").trim().split("(?<=[.!?])\\s+",2)[0];
        if (sentence.length()<25 || sentence.length()>340) return null;
        Matcher term=TERM.matcher(sentence);
        int start=-1,end=-1;
        while (term.find()) {
            boolean numeric=Character.isDigit(term.group().charAt(0));
            if (numeric || term.group().length()>end-start) {
                start=term.start(); end=term.end();
                if (numeric) break;
            }
        }
        return start<0?null:sentence.substring(0,start)+"____"+sentence.substring(end);
    }
}
