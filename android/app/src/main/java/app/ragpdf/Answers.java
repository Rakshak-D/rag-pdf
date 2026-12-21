package app.ragpdf;

import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.*;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;
import javax.net.ssl.HttpsURLConnection;

final class Answers {
    private static final String ALIAS = "ragpdf.openai";
    private static synchronized SecretKey key() throws Exception {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        if (store.containsAlias(ALIAS)) return (SecretKey) store.getKey(ALIAS, null);
        KeyGenerator generator = KeyGenerator.getInstance("AES", "AndroidKeyStore");
        generator.init(new KeyGenParameterSpec.Builder(ALIAS,
            KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());
        return generator.generateKey();
    }

    static void save(SharedPreferences prefs, String model, String secret) throws Exception {
        save(prefs,"OpenAI",model,secret);
    }

    private static String base(String provider) throws IOException {
        switch (provider) {
            case "Gemini": return "https://generativelanguage.googleapis.com/v1beta/openai/";
            case "OpenAI": return "https://api.openai.com/v1/";
            case "xAI": return "https://api.x.ai/v1/";
            case "Anthropic": return "https://api.anthropic.com/v1/";
            case "OpenRouter": return "https://openrouter.ai/api/v1/";
            case "Groq": return "https://api.groq.com/openai/v1/";
            default: throw new IOException();
        }
    }

    // The active fields remain readable by existing installs. Inactive profiles
    // keep their encrypted bytes and IV together in the same atomic preference edit.
    private static String prefix(String provider) { return "profile."+provider+"."; }

    static String provider(SharedPreferences prefs) { return prefs.getString("provider","OpenAI"); }

    static synchronized boolean saved(SharedPreferences prefs,String name) {
        return (prefs.contains("key") && name.equals(provider(prefs))) || prefs.contains(prefix(name)+"key");
    }

    static synchronized String model(SharedPreferences prefs,String name) {
        return prefs.getString(prefs.contains("key") && name.equals(provider(prefs)) ?
            "model" : prefix(name)+"model","");
    }

    private static void archive(SharedPreferences prefs,SharedPreferences.Editor edit) {
        if (!prefs.contains("key")) return;
        String id=prefix(provider(prefs));
        edit.putString(id+"model",prefs.getString("model",""))
            .putString(id+"key",prefs.getString("key",null))
            .putString(id+"iv",prefs.getString("iv",null))
            .putBoolean(id+"legacy",!prefs.contains("provider"));
    }

    static synchronized void save(SharedPreferences prefs,String provider,String model,String secret) throws Exception {
        base(provider);
        boolean replacing=!secret.isEmpty();
        if (!replacing) secret=stored(prefs,provider);
        if (!model.matches("[A-Za-z0-9._:/-]{1,120}") || !secret.matches("[!-~]{1,4096}") ||
                model.contains(secret)) throw new IOException();
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, key());
        cipher.updateAAD(provider.getBytes(StandardCharsets.UTF_8));
        byte[] ciphertext = cipher.doFinal(secret.getBytes(StandardCharsets.UTF_8));
        SharedPreferences.Editor edit=prefs.edit();
        if (!provider.equals(provider(prefs))) archive(prefs,edit);
        String id=prefix(provider);
        if (replacing) revoke(prefs,edit,provider);
        if (!edit.remove(id+"key").remove(id+"iv").remove(id+"legacy").remove(id+"model")
            .putString("key", Base64.encodeToString(ciphertext, Base64.NO_WRAP))
            .putString("iv", Base64.encodeToString(cipher.getIV(), Base64.NO_WRAP))
            .putString("provider",provider).putString("model",model).commit()) throw new IOException();
    }

    private static void revoke(SharedPreferences prefs,SharedPreferences.Editor edit,String provider) {
        edit.remove("consent."+provider);
        for (String k:prefs.getAll().keySet())
            if (k.startsWith("sent.") && prefs.getString(k,"").startsWith(provider+"|")) edit.remove(k);
    }

    static synchronized void remove(SharedPreferences prefs,String name) throws IOException {
        base(name);
        String id=prefix(name);
        SharedPreferences.Editor edit=prefs.edit().putString(id+"model",model(prefs,name))
            .remove(id+"key").remove(id+"iv").remove(id+"legacy");
        revoke(prefs,edit,name);
        if (name.equals(provider(prefs))) edit.remove("key").remove("iv").remove("model").remove("provider");
        if (!edit.commit()) throw new IOException();
    }

    static synchronized String secret(SharedPreferences prefs,String expected) throws Exception {
        if (!expected.equals(provider(prefs)) || !prefs.contains("key")) throw new IOException("Provider changed");
        return stored(prefs,expected);
    }

    static synchronized String stored(SharedPreferences prefs,String expected) throws Exception {
        base(expected);
        boolean active=prefs.contains("key") && expected.equals(provider(prefs));
        String id=active?"":prefix(expected);
        if (!prefs.contains(id+"key")) throw new IOException();
        boolean legacy=active?!prefs.contains("provider"):prefs.getBoolean(id+"legacy",false);
        if (legacy && !"OpenAI".equals(expected)) throw new IOException();
        Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE,key(),new GCMParameterSpec(128,
            Base64.decode(prefs.getString(id+"iv",""),Base64.NO_WRAP)));
        if (!legacy) cipher.updateAAD(expected.getBytes(StandardCharsets.UTF_8));
        return new String(cipher.doFinal(Base64.decode(prefs.getString(id+"key",""),Base64.NO_WRAP)),
            StandardCharsets.UTF_8);
    }

    static final class Failure extends IOException {
        Failure(int status) {
            super(status==429 ? "Provider limit reached. Try later." :
                  status==401 || status==403 ? "Check your key and account access." :
                  "Provider request failed. Check the model and connection.");
        }
    }

    static HttpsURLConnection connect(String provider,String secret,String route) throws Exception {
        boolean nativeList=provider.equals("Gemini") && route.startsWith("models?");
        String url=nativeList?"https://generativelanguage.googleapis.com/v1beta/":base(provider);
        HttpsURLConnection c=(HttpsURLConnection)new URL(url+route).openConnection();
        c.setInstanceFollowRedirects(false);
        c.setConnectTimeout(10000);
        c.setReadTimeout(60000);
        c.setUseCaches(false);
        if (nativeList) c.setRequestProperty("x-goog-api-key",secret);
        else if (provider.equals("Anthropic")) {
            c.setRequestProperty("x-api-key",secret);
            c.setRequestProperty("anthropic-version","2023-06-01");
        } else c.setRequestProperty("Authorization","Bearer "+secret);
        return c;
    }

    static JSONObject request(String provider,String secret,String route,JSONObject body) throws Exception {
        HttpsURLConnection c=connect(provider,secret,route);
        try {
            if (body != null) {
                byte[] payload = body.toString().getBytes(StandardCharsets.UTF_8);
                c.setRequestMethod("POST");
                c.setFixedLengthStreamingMode(payload.length);
                c.setDoOutput(true);
                c.setRequestProperty("Content-Type","application/json");
                try (OutputStream out = c.getOutputStream()) { out.write(payload); }
            }
            int status = c.getResponseCode();
            if (status!=200) throw new Failure(status);
            try (InputStream in = c.getInputStream()) {
                byte[] raw = in.readNBytes(2000001);
                if (raw.length>2000000) throw new IOException();
                return new JSONObject(new String(raw, StandardCharsets.UTF_8));
            }
        } finally { c.disconnect(); }
    }

    interface Transport {
        JSONObject call(String provider,String secret,String route,JSONObject body) throws Exception;
    }

}
