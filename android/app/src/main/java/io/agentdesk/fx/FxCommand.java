package io.agentdesk.fx;
import java.nio.charset.StandardCharsets;
public final class FxCommand {
 private FxCommand(){}
 private static void must(boolean yes,String msg){if(!yes)throw new IllegalArgumentException(msg);}
 private static String base64(byte[] b){String chars="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";StringBuilder s=new StringBuilder((b.length+2)/3*4);int acc=0,bits=0;for(byte v:b){acc=(acc<<8)|(v&255);bits+=8;while(bits>=6){bits-=6;s.append(chars.charAt((acc>>>bits)&63));}}if(bits>0)s.append(chars.charAt((acc<<(6-bits))&63));while(s.length()%4!=0)s.append('=');return s.toString();}
 public static String compose(String provider,String profile,String model,String effort,String prompt){
   boolean gemini="gemini".equals(provider);
   must(gemini||"chatgpt".equals(provider),"Неизвестный провайдер");
   must(profile!=null && profile.matches("[A-Za-z0-9][A-Za-z0-9_-]{0,47}"),"Проверьте имя профиля (1–48 символов)");
   must(model!=null && model.matches(gemini?"[a-z0-9][a-z0-9.-]{0,119}":"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}"),"Нужен точный ID модели");
   must(effort!=null && effort.matches(gemini?"default|minimal|low|medium|high|xhigh":"default|none|minimal|low|medium|high|xhigh|max"),"Неподдерживаемый режим");
   must(prompt!=null && prompt.length()>0 && prompt.length()<=65536 && prompt.indexOf(0)<0 && StandardCharsets.UTF_8.newEncoder().canEncode(prompt),"Недопустимый текст сообщения");
   boolean text=false;for(int i=0;i<prompt.length();i++){char c=prompt.charAt(i);if(!Character.isWhitespace(c)&&!Character.isSpaceChar(c)&&c!=0x85){text=true;break;}}
   byte[] b=prompt.getBytes(StandardCharsets.UTF_8);must(text && b.length<=65536,"Нужно непустое сообщение до 65536 байт UTF-8");
   return "printf '%s' '"+base64(b)+"' | base64 -d | python3 -m agentdesk fx send --provider '"+provider+"' --profile '"+profile+"' --model '"+model+"' --effort '"+effort+"' --allow-live --max-turns 1";
 }
}
