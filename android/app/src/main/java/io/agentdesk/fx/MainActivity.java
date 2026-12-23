package io.agentdesk.fx;

import android.app.Activity;
import android.app.AlertDialog;
import android.os.Bundle;
import android.os.Build;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.text.InputFilter;
import android.text.InputType;
import android.view.View;
import android.view.WindowInsets;
import android.widget.*;
import org.json.JSONObject;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class MainActivity extends Activity {
  static final int BG=0xff0c1721, PANEL=0xff152735, FG=0xffedf5f7, MUTED=0xffb3c5ce, TEAL=0xff86ead8;
  LinearLayout body, bridge; ScrollView scroll; Spinner service;
  EditText profile,model,effort,prompt,origin,token; TextView output;
  CheckBox permit; Button go,providers,models; boolean busy;
  final ExecutorService queue=Executors.newSingleThreadExecutor();
  int dp(float v){return (int)(v*getResources().getDisplayMetrics().density+0.5f);}
  GradientDrawable shape(int color,int r){GradientDrawable g=new GradientDrawable();g.setColor(color);g.setCornerRadius(dp(r));return g;}
  LinearLayout column(){LinearLayout v=new LinearLayout(this);v.setOrientation(LinearLayout.VERTICAL);return v;}
  void place(LinearLayout parent,View view,int top){LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(-1,-2);lp.topMargin=dp(top);parent.addView(view,lp);}
  TextView label(LinearLayout p,String text,int size,int color,int top){TextView v=new TextView(this);v.setText(text);v.setTextSize(size);v.setTextColor(color);place(p,v,top);return v;}
  void bold(TextView v){v.setTypeface(Typeface.DEFAULT,Typeface.BOLD);}
  LinearLayout panel(String title){LinearLayout c=column();c.setBackground(shape(PANEL,16));c.setPadding(dp(16),dp(13),dp(16),dp(16));place(body,c,14);bold(label(c,title,18,FG,0));return c;}
  Button button(LinearLayout p,String title,View.OnClickListener click){Button b=new Button(this);b.setAllCaps(false);b.setText(title);b.setTextColor(BG);b.setBackground(shape(TEAL,12));b.setMinHeight(dp(48));place(p,b,10);b.setOnClickListener(click);return b;}
  EditText field(LinearLayout p,String title,String hint,String value,int type,int cap){TextView l=label(p,title,13,MUTED,10);EditText e=new EditText(this);e.setId(View.generateViewId());l.setLabelFor(e.getId());e.setInputType(type);e.setHint(hint);e.setText(value);e.setTextSize(16);e.setTextColor(FG);e.setHintTextColor(MUTED);e.setFilters(new InputFilter[]{new InputFilter.LengthFilter(cap)});e.setSaveEnabled(false);if(Build.VERSION.SDK_INT>=26)e.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);place(p,e,2);return e;}
  String val(EditText x){return x.getText().toString().trim();}
  String id(){return service.getSelectedItemPosition()==0?"chatgpt":"gemini";}
  void show(String s){output.setText(s.length()>16000?s.substring(0,16000)+"\n[вывод сокращён]":s);output.post(()->{int[] pos=new int[2];int[] base=new int[2];output.getLocationInWindow(pos);scroll.getLocationInWindow(base);scroll.smoothScrollBy(0,pos[1]-base[1]-dp(64));});}
  String message(){String s=prompt.getText().toString();if(s.trim().isEmpty()||s.getBytes(StandardCharsets.UTF_8).length>8192)throw new IllegalArgumentException("Введите запрос: от 1 до 8192 байт UTF-8.");return s;}
  String required(EditText e,String name){String s=val(e);if(s.isEmpty())throw new IllegalArgumentException("Заполните поле: "+name);return s;}
  @Override public void onCreate(Bundle b){super.onCreate(b);getWindow().setStatusBarColor(BG);getWindow().setNavigationBarColor(BG);scroll=new ScrollView(this);scroll.setFillViewport(true);scroll.setBackgroundColor(BG);body=column();body.setFocusableInTouchMode(true);body.setPadding(dp(16),dp(20),dp(16),dp(28));scroll.addView(body);setContentView(scroll);
    if(Build.VERSION.SDK_INT>=30)scroll.setOnApplyWindowInsetsListener((v,i)->{android.graphics.Insets a=i.getInsets(WindowInsets.Type.systemBars()|WindowInsets.Type.displayCutout());v.setPadding(a.left,a.top,a.right,a.bottom);return i;});
    bold(label(body,"ФХ   /   ПУЛЬТ АГЕНТА",12,TEAL,0));bold(label(body,"AgentDesk FX",32,FG,4));label(body,"Подготовьте запрос на телефоне. Без вашей команды в сеть ничего не отправляется.",15,MUTED,5);
    LinearLayout c=panel("01   Запрос");TextView sl=label(c,"Сервис",13,MUTED,9);service=new Spinner(this);service.setId(View.generateViewId());sl.setLabelFor(service.getId());ArrayAdapter<String> a=new ArrayAdapter<>(this,android.R.layout.simple_spinner_item,new String[]{"ChatGPT","Gemini"});a.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);service.setAdapter(a);place(c,service,3);
    profile=field(c,"Локальный профиль","например, personal","default",1,64);model=field(c,"Точный ID модели","из каталога выбранного профиля","",1,256);effort=field(c,"Уровень рассуждения","например, default","default",1,48);prompt=field(c,"Сообщение","Введите текст…","",InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_FLAG_MULTI_LINE,8192);prompt.setMinLines(2);prompt.setMaxLines(6);
    button(c,"Демо без сети",v->{try{String s=message();JSONObject j=new JSONObject().put("mode","offline_demo").put("provider",id()).put("profile",val(profile)).put("model",val(model)).put("effort",val(effort)).put("prompt_utf8_bytes",s.getBytes(StandardCharsets.UTF_8).length);show("Проверка формы прошла. Это не ответ ИИ. Сетевых вызовов: 0.\n\n"+j.toString(2));}catch(Exception x){show(x.getMessage());}});
    button(c,"Скопировать команду Linux",v->{try{final String cmd=FxCommand.compose(id(),required(profile,"профиль"),required(model,"модель"),required(effort,"уровень"),message());new AlertDialog.Builder(this).setTitle("Команда для вашего Linux").setMessage("В буфер попадёт текст запроса. Телефон не выполняет команду. Если запустить её на Linux, будет отправлен один реальный запрос.\n\n"+cmd).setPositiveButton("Скопировать",(d,w)->{ClipboardManager cb=(ClipboardManager)getSystemService(Context.CLIPBOARD_SERVICE);cb.setPrimaryClip(ClipData.newPlainText("AgentDesk FX",cmd));show("Команда скопирована. Запрос не отправлен.");}).setNegativeButton("Отмена",null).show();}catch(Exception x){show(x.getMessage());}});
    LinearLayout net=panel("02   Подключение");label(net,"Необязательно. Нужен ваш приватный HTTPS-шлюз AgentDesk FX. Токен сопряжения не является ключом ChatGPT или Gemini.",14,MUTED,5);Button toggle=button(net,"Настроить шлюз",null);bridge=column();place(net,bridge,2);bridge.setVisibility(View.GONE);toggle.setOnClickListener(v->{boolean open=bridge.getVisibility()!=View.VISIBLE;bridge.setVisibility(open?View.VISIBLE:View.GONE);toggle.setText(open?"Скрыть настройки":"Настроить шлюз");});
    origin=field(bridge,"Адрес вашего шлюза","https://ваш-домен","",InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_URI,512);token=field(bridge,"Токен сопряжения (только в памяти)","Не вводите данные аккаунта","",InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_PASSWORD,256);
    providers=button(bridge,"Проверить сервисы",v->remote(0));models=button(bridge,"Получить модели профиля",v->remote(1));permit=new CheckBox(this);permit.setText("Разрешить одну отправку через шлюз (в live-режиме расходуется квота)");permit.setTextColor(FG);permit.setSaveEnabled(false);place(bridge,permit,8);go=button(bridge,"Отправить через шлюз",v->remote(2));
    LinearLayout result=panel("03   Результат");output=label(result,"Готово к автономной проверке.",15,FG,8);output.setTextIsSelectable(true);output.setTypeface(Typeface.MONOSPACE);
  }
  void lock(boolean value){busy=value;go.setEnabled(!value);models.setEnabled(!value);providers.setEnabled(!value);}
  void remote(int operation){if(busy)return;try{final String url=required(origin,"HTTPS-адрес"), key=required(token,"токен сопряжения"), p=id(),f=operation==0?"":required(profile,"профиль"),m=operation==2?required(model,"модель"):"",e=operation==2?required(effort,"уровень"):"",s=operation==2?message():"";if(operation==2&&!permit.isChecked()){show("Сначала разрешите одну отправку через шлюз.");return;}final FxClient client=new FxClient(url,key);if(operation==2)permit.setChecked(false);lock(true);show("Запрос к вашему шлюзу…");queue.execute(()->{String r;try{r=operation==0?client.providers():operation==1?client.models(p,f):client.send(p,f,m,e,s,true);}catch(Exception ex){r="Сбой шлюза: "+ex.getClass().getSimpleName()+". Проверьте адрес, сопряжение и выбранные параметры."+(operation==2?" Если связь прервалась, исход неизвестен. Автоматического повтора нет.":"");}final String result=r;runOnUiThread(()->{if(!isFinishing()&&!isDestroyed()){lock(false);show(result);}});});}catch(Exception ex){show("Проверьте параметры: "+(ex instanceof IllegalArgumentException&&ex.getMessage()!=null&&ex.getMessage().startsWith("Заполните поле:")?ex.getMessage():"нужны HTTPS-адрес, токен и корректные поля запроса."));}}
  @Override public void onDestroy(){queue.shutdownNow();if(token!=null)token.setText("");super.onDestroy();}
}
