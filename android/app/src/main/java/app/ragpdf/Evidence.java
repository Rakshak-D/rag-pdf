package app.ragpdf;

import java.text.Normalizer;
import java.util.*;
import java.util.regex.*;

/** Conservative alignment. Context can be useful without being a source for a claim. */
final class Evidence {
    private static final Pattern TOKEN=Pattern.compile("[+-]?\\p{N}+(?:[.,]\\p{N}+)*|[\\p{L}\\p{M}]+|%");
    private static final Pattern STOP=Pattern.compile(
        "a|an|the|is|what|of|are|which|in|does|to|and|this|how|was|for|it|on|do|both|pdf|documents|at|by|from|were|that|as|with|compare|did|or|has|have");
    private static final Pattern NUMBER=Pattern.compile("[+-]?\\p{N}.*");
    private static final Pattern UNIT=Pattern.compile("w|kw|mw|wh|kwh|j|v|a|ma|kg|g|mg|km|m|cm|mm|s|ms|hz|%|usd|inr|k|c|f|ml|l|pa|mpa|gb|mb");

    static String normalize(String text) {
        return Normalizer.normalize(text,Normalizer.Form.NFKC).toLowerCase(Locale.ROOT)
            .replace("\u00ad","").replace('−','-').replaceAll("(?<=\\p{L})-\\s*\\R\\s*(?=\\p{L})","");
    }

    static Set<String> terms(String text) {
        Set<String> words=new LinkedHashSet<>();
        Matcher m=TOKEN.matcher(normalize(text));
        while (m.find()) {
            String w=m.group();
            if (w.matches("watts?")) w="w";
            if (w.matches("kilowatts?")) w="kw";
            if (!STOP.matcher(w).matches() && w.length()<=100) words.add(w);
        }
        return words;
    }

    static boolean precise(String text) {
        return text.trim().length()>=3 && !terms(text).isEmpty();
    }

    private static List<String> measurements(String text) {
        List<String> found=new ArrayList<>();
        Matcher m=TOKEN.matcher(normalize(text));
        String pending=null;
        while (m.find()) {
            String w=m.group();
            if (w.matches("watts?")) w="w";
            if (w.matches("kilowatts?")) w="kw";
            if (pending!=null) found.add(pending+(UNIT.matcher(w).matches()?" "+w:""));
            pending=NUMBER.matcher(w).matches()?w:null;
        }
        if (pending!=null) found.add(pending);
        return found;
    }

    static boolean comparison(String question) {
        return normalize(question).matches("(?s).*\\b(compare|comparison|versus|vs|separately|contrast)\\b.*");
    }

    // Only supplement from a verbatim, unambiguous measurement in the actual model context.
    static String measurementLine(String query,String body) {
        Set<String> wanted=terms(query);
        if (wanted.stream().allMatch(t->UNIT.matcher(t).matches())) return "";
        for (String line:body.split("(?<=[.!?])\\s+|\\R+")) {
            if (line.length()>240 || !terms(line).containsAll(wanted)) continue;
            List<String> values=measurements(line);
            if (values.size()==1 && values.get(0).contains(" ")) return line.trim();
        }
        return "";
    }

    static String support(String answer,String body,int doc,List<String> titles) {
        Set<String> other=new HashSet<>();
        for (String title:titles) other.addAll(terms(title));
        other.removeAll(terms(titles.get(doc)));
        String best="";
        int score=0;
        String[] lines=body.split("(?<=[.!?])\\s+|\\R+");
        for (String claim:answer.split("(?<=[.!?])\\s+|\\R+|(?i)\\s+(?:and|but|while|whereas)\\s+|;\\s*")) {
            Set<String> words=terms(claim);
            if (!Collections.disjoint(words,other)) continue;
            List<String> values=measurements(claim);
            for (String line:lines) {
                if (!precise(line)) continue;
                Set<String> shared=terms(line);
                if (words.contains("not")!=shared.contains("not")) continue;
                shared.retainAll(words);
                if (shared.size()<2) continue;
                if (!values.isEmpty() && !measurements(line).containsAll(values)) continue;
                if (values.isEmpty() && shared.size()<3 && !normalize(line).contains(normalize(claim.trim()))) continue;
                int weight=shared.size()+values.size()*4;
                if (weight>score) { best=line.trim(); score=weight; }
            }
        }
        return best;
    }
}
