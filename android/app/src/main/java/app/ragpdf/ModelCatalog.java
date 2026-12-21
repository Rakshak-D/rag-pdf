package app.ragpdf;

import java.io.IOException;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.*;
import org.json.*;

/** Only follow opaque cursors on the configured service. A list cannot guarantee account access. */
final class ModelCatalog {
    static List<String> list(String provider,String secret,int slot,Answers.Transport transport) throws Exception {
        boolean google=provider.equals("Gemini");
        String path=google?"models?pageSize=100":"models";
        Set<String> visited=new HashSet<>(), names=new TreeSet<>();
        for (int page=0;page<12;page++) {
            if (!visited.add(path)) throw new IOException();
            JSONObject payload=transport.call(provider,secret,path,null);
            JSONArray data=payload.getJSONArray(google?"models":"data");
            for (int i=0;i<data.length();i++) {
                JSONObject model=data.getJSONObject(i);
                String id=model.getString(google?"name":"id").replaceFirst("^models/","");
                if (!id.matches("[A-Za-z0-9._:/-]{1,120}") || id.contains(secret)) continue;
                if (google) {
                    JSONArray methods=model.optJSONArray("supportedGenerationMethods");
                    if (methods!=null && !has(methods,slot==1?"embedContent":"generateContent")) continue;
                }
                if (provider.equals("OpenAI") && (slot==1)!=id.contains("embedding")) continue;
                if (slot!=1 && id.matches("(?i).*(embed|whisper|moderation|tts-|dall-e|transcrib|rerank).*")) continue;
                JSONObject architecture=model.optJSONObject("architecture");
                JSONArray inputs=architecture==null?null:architecture.optJSONArray("input_modalities");
                if (slot==2 && inputs!=null && !has(inputs,"image")) continue;
                JSONArray outputs=architecture==null?null:architecture.optJSONArray("output_modalities");
                if (slot!=1 && outputs!=null && !has(outputs,"text")) continue;
                if (names.size()>=1500) throw new IOException();
                names.add(id);
            }
            String cursor=google?payload.optString("nextPageToken",""):
                provider.equals("Anthropic") && payload.optBoolean("has_more")?payload.getString("last_id"):"";
            if (cursor.isEmpty()) return new ArrayList<>(names);
            if (cursor.length()>2048 || cursor.contains(secret)) throw new IOException();
            path=(google?"models?pageSize=100&pageToken=":"models?after_id=")+
                URLEncoder.encode(cursor,StandardCharsets.UTF_8.name());
        }
        throw new IOException();
    }

    private static boolean has(JSONArray values,String expected) {
        for (int i=0;i<values.length();i++) if (expected.equals(values.optString(i))) return true;
        return false;
    }
}