package app.ragpdf;

import android.util.Base64;
import org.json.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.function.Consumer;
import javax.net.ssl.HttpsURLConnection;

/** One user-initiated POST. Only public answer text is passed to the conversation. */
final class Cloud {
    interface Transport {
        String stream(Cloud call,String provider,String secret,JSONObject body,Consumer<String> text) throws Exception;
    }
    static final Transport NETWORK=Cloud::post;
    volatile boolean cancelled;
    private volatile HttpsURLConnection connection;

    void cancel() {
        cancelled=true;
        HttpsURLConnection active=connection;
        if (active!=null) new Thread(active::disconnect,"Cancel answer").start();
    }

    static JSONObject message(String role,Object content) throws JSONException {
        return new JSONObject().put("role",role).put("content",content);
    }

    static JSONObject payload(String provider,String model,int limit,String instruction,JSONArray history,
                              String question,byte[] image) throws Exception {
        boolean claude=provider.equals("Anthropic");
        JSONArray messages=new JSONArray();
        if (!claude) messages.put(message("system",instruction));
        for (int i=0;i<history.length();i++) messages.put(history.get(i));
        Object content=question;
        if (image!=null) {
            if (image.length>2000000) throw new IOException();
            String data=Base64.encodeToString(image,Base64.NO_WRAP);
            JSONObject picture=claude ?
                new JSONObject().put("type","image").put("source",new JSONObject()
                    .put("type","base64").put("media_type","image/png").put("data",data)):
                new JSONObject().put("type","image_url").put("image_url",new JSONObject()
                    .put("url","data:image/png;base64,"+data));
            content=new JSONArray().put(new JSONObject().put("type","text").put("text",question)).put(picture);
        }
        messages.put(message("user",content));
        String cap=provider.equals("Groq") || provider.equals("OpenAI")?"max_completion_tokens":"max_tokens";
        JSONObject body=new JSONObject().put("model",model).put("messages",messages)
            .put("stream",true).put(cap,limit);
        if (claude) body.put("system",instruction);
        return body;
    }

    private String post(String provider,String secret,JSONObject body,Consumer<String> text) throws Exception {
        boolean claude=provider.equals("Anthropic");
        HttpsURLConnection c=Answers.connect(provider,secret,claude?"messages":"chat/completions");
        connection=c;
        try {
            byte[] bytes=body.toString().getBytes(StandardCharsets.UTF_8);
            c.setRequestMethod("POST");
            c.setFixedLengthStreamingMode(bytes.length);
            c.setRequestProperty("Content-Type","application/json");
            c.setRequestProperty("Accept","text/event-stream");
            c.setDoOutput(true);
            if (cancelled) throw new InterruptedIOException();
            try (OutputStream out=c.getOutputStream()) { out.write(bytes); }
            int status=c.getResponseCode();
            if (status!=200) throw new Answers.Failure(status);
            try (InputStream in=c.getInputStream()) { return read(in,claude,text); }
        } finally { connection=null; c.disconnect(); }
    }

    String read(InputStream input,boolean claude,Consumer<String> text) throws Exception {
        BufferedReader in=new BufferedReader(new InputStreamReader(input,StandardCharsets.UTF_8));
        StringBuilder line=new StringBuilder();
        String reason="";
        long deadline=android.os.SystemClock.elapsedRealtime()+600000;
        for (int count=0;count<8000000 && !cancelled;count++) {
            if ((count&4095)==0 && android.os.SystemClock.elapsedRealtime()>deadline) throw new InterruptedIOException();
            int next=in.read();
            if (next<0) break;
            if (next!='\n') {
                if (line.length()>262144) throw new IOException();
                line.append((char)next);
                continue;
            }
            String data=line.toString().trim();
            line.setLength(0);
            if (!data.startsWith("data:")) continue;
            data=data.substring(5).trim();
            if (data.equals("[DONE]")) break;
            JSONObject event=new JSONObject(data);
            if (event.has("error")) throw new IOException();
            if (claude) {
                String type=event.optString("type");
                JSONObject delta=event.optJSONObject("delta");
                if (type.equals("content_block_delta") && delta!=null && "text_delta".equals(delta.optString("type")))
                    text.accept(delta.getString("text"));
                if (type.equals("message_delta") && delta!=null) reason=delta.optString("stop_reason","");
                if (type.equals("message_stop")) break;
            } else {
                JSONArray choices=event.optJSONArray("choices");
                if (choices==null || choices.length()==0) continue;
                JSONObject choice=choices.getJSONObject(0);
                JSONObject delta=choice.optJSONObject("delta");
                if (delta!=null && delta.opt("content") instanceof String) text.accept(delta.getString("content"));
                if (!choice.isNull("finish_reason")) { reason=choice.getString("finish_reason"); break; }
            }
        }
        if (cancelled) return "Cancelled";
        switch (reason) {
            case "stop": case "end_turn": case "stop_sequence": return "Complete";
            case "length": case "max_tokens": return "Truncated";
            case "content_filter": case "refusal": return "Filtered";
            default: throw new EOFException();
        }
    }
}
