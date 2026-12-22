package app.dailypilot.companion;

import android.webkit.WebView;

/**
 * 网页里一直循环的动画（一个闪的小点就够）会让整页每秒重画 120 次，占满一个多核。
 * 几秒没人碰，就让它们停在原地；手指一碰，接着动。只播一遍的动画不受影响。
 */
final class Calm {
    private Calm() { }

    private static final String JS =
            "(function(){if(window.__dpCalm)return;window.__dpCalm=1;"
            + "var still=false,timer=0,held=[],due=[],raf=window.requestAnimationFrame.bind(window),caf=window.cancelAnimationFrame.bind(window);"
            + "window.requestAnimationFrame=function(f){return still?-due.push(f):raf(f);};"
            + "window.cancelAnimationFrame=function(id){if(id<0)due[-id-1]=null;else caf(id);};"
            + "function rest(){still=true;held=(document.getAnimations?document.getAnimations():[]).filter(function(a){"
            + "var t=a.playState==='running'&&a.effect&&a.effect.getComputedTiming();return t&&t.iterations===Infinity;});"
            + "held.forEach(function(a){a.pause();});}"
            + "function wake(){clearTimeout(timer);timer=setTimeout(rest,5000);if(!still)return;still=false;"
            + "held.forEach(function(a){try{a.play();}catch(e){}});held=[];"
            + "var go=due;due=[];go.forEach(function(f){if(f)raf(f);});}"
            + "['touchstart','touchmove','scroll','click'].forEach(function(e){window.addEventListener(e,wake,{passive:true,capture:true});});"
            + "document.addEventListener('visibilitychange',function(){if(!document.hidden)wake();});"
            + "wake();})();";

    static void on(WebView v) {
        try { if (v != null) v.evaluateJavascript(JS, null); } catch (Throwable ignored) { }
    }
}
