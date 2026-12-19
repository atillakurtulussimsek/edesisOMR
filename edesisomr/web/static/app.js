(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var file = null, maxMb = 200, busy = false;

  function show(id, on) { $(id).hidden = !on; }
  function msg(t) { $("msg").textContent = t || ""; show("msg", !!t); }
  function mb(n) { return (n / 1048576).toFixed(1) + " MB"; }

  function setFile(f) {
    msg("");
    if (!f) return;
    if (!/\.pdf$/i.test(f.name)) { msg("Yalnızca PDF dosyaları kabul edilir."); return; }
    if (f.size > maxMb * 1048576) { msg("Dosya çok büyük (azami " + maxMb + " MB)."); return; }
    file = f;
    $("drop-title").textContent = f.name;
    $("drop-sub").textContent = mb(f.size) + " - değiştirmek için tıklayın";
    $("go").disabled = false;
  }

  var drop = $("drop"), input = $("file");
  drop.addEventListener("click", function () { if (!busy) input.click(); });
  drop.addEventListener("keydown", function (e) {
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); }
  });
  input.addEventListener("change", function () { setFile(input.files[0]); });
  ["dragenter", "dragover"].forEach(function (ev) {
    drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.add("over"); });
  });
  ["dragleave", "drop"].forEach(function (ev) {
    drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.remove("over"); });
  });
  drop.addEventListener("drop", function (e) {
    if (e.dataTransfer.files.length) setFile(e.dataTransfer.files[0]);
  });

  function progress(title, text, pct) {
    $("p-title").textContent = title;
    $("p-text").textContent = text;
    $("bar-fill").style.width = Math.max(0, Math.min(100, pct)) + "%";
  }

  function fail(text) {
    busy = false;
    show("progress", false);
    show("upload", true);
    $("go").disabled = !file;
    msg(text);
  }

  function upload() {
    msg("");
    busy = true;
    $("go").disabled = true;
    show("upload", false);
    show("progress", true);
    show("result", false);
    progress("Yükleniyor", "0%", 0);
    var q = "?ad=" + encodeURIComponent(file.name);
    var x = new XMLHttpRequest();
    x.open("POST", "/api/jobs" + q);
    x.setRequestHeader("Content-Type", "application/pdf");
    x.upload.onprogress = function (e) {
      if (e.lengthComputable) {
        var p = Math.round(e.loaded * 100 / e.total);
        progress("Yükleniyor", mb(e.loaded) + " / " + mb(e.total) + " (" + p + "%)", p);
      }
    };
    x.onerror = function () { fail("Bağlantı hatası."); };
    x.onload = function () {
      var d = {};
      try { d = JSON.parse(x.responseText); } catch (e) { /* boş */ }
      if (x.status !== 202) { fail(d.detail || "Yükleme başarısız (" + x.status + ")."); return; }
      progress("Okunuyor", "Sırada bekliyor...", 0);
      poll(d.id);
    };
    x.send(file);
  }

  function poll(id) {
    fetch("/api/jobs/" + id).then(function (r) {
      if (!r.ok) throw new Error(r.status);
      return r.json();
    }).then(function (j) {
      if (j.durum === "error") { fail(j.hata || "Okuma başarısız."); return; }
      if (j.durum === "done") { done(j); return; }
      if (j.durum === "queued") progress("Okunuyor", "Sırada bekliyor...", 0);
      else progress("Okunuyor", "Sayfa " + j.sayfa + " / " + j.toplam,
        j.toplam ? j.sayfa * 100 / j.toplam : 0);
      setTimeout(function () { poll(id); }, 700);
    }).catch(function () { fail("Durum alınamadı; süre dolmuş veya bağlantı kopmuş olabilir."); });
  }

  function cell(tr, text, cls) {
    var td = document.createElement("td");
    td.textContent = text;
    if (cls) td.className = cls;
    tr.appendChild(td);
  }

  function done(j) {
    busy = false;
    var o = j.ozet;
    show("progress", false);
    show("result", true);
    $("s-pages").textContent = o.sayfa_sayisi;
    $("s-warn").textContent = o.uyarili_sayfa;
    $("s-unread").textContent = o.okunmayan_sayfa || 0;
    show("s-unread-box", (o.okunmayan_sayfa || 0) > 0);

    var nl = $("notices");
    nl.textContent = "";
    (o.mesajlar || []).forEach(function (m) {
      var li = document.createElement("li");
      li.textContent = m;
      nl.appendChild(li);
    });
    show("notices", (o.mesajlar || []).length > 0);

    // Otomatik tanınan yeni form(lar): bilgi + ızgara önizlemesi
    var ab = $("auto-box");
    ab.textContent = "";
    (j.otomatik || []).forEach(function (a) {
      var box = document.createElement("div");
      box.className = "auto";
      var p = document.createElement("p");
      var ders = (a.dersler || []).map(function (d) { return d.ad + " " + d.ilk + "–" + d.son; }).join(", ");
      p.textContent = "Yeni form tanındı: " + a.blok + " blok, " + a.soru + " soru (dersler: " +
        (ders || "-") + "). Lütfen ızgarayı kontrol edin.";
      box.appendChild(p);
      var w = document.createElement("p");
      w.className = "w";
      w.textContent = "Şablon: " + a.id + " (otomatik, güven " + Math.round(a.guven * 100) + "%)" +
        ((a.uyarilar || []).length ? " · " + a.uyarilar.join("; ") : "");
      box.appendChild(w);
      if (a.onizleme) {
        var link = document.createElement("a");
        link.href = a.onizleme;
        link.target = "_blank";
        link.rel = "noopener";
        var img = document.createElement("img");
        img.src = a.onizleme;
        img.alt = "Tespit edilen ızgara (ilk sayfa)";
        link.appendChild(img);
        box.appendChild(link);
      }
      ab.appendChild(box);
    });
    show("auto-box", (j.otomatik || []).length > 0);

    ["csv", "xlsx"].forEach(function (f) {
      $("dl-" + f).href = "/api/jobs/" + j.id + "/indir/" + f;
      $("dl-" + f).setAttribute("download", j.dosyalar[f]);
    });
    var box = $("dl-box");
    Array.prototype.slice.call(box.querySelectorAll(".dl-txt")).forEach(function (a) { box.removeChild(a); });
    (j.dosyalar.txt_listesi || []).slice().reverse().forEach(function (t) {
      var a = document.createElement("a");
      a.className = "primary btn dl-txt";
      a.href = t.yol;
      a.setAttribute("download", t.ad);
      a.textContent = t.ad + " indir";
      box.insertBefore(a, box.firstChild);
    });

    var ul = $("warn-list");
    ul.textContent = "";
    o.uyarilar.forEach(function (w) {
      var li = document.createElement("li");
      li.textContent = "Sayfa " + w.sayfa + ": " + w.uyarilar.join("; ");
      ul.appendChild(li);
    });
    show("warn-box", o.uyarilar.length > 0);
    $("warn-box").open = o.uyarilar.length > 0 && o.uyarilar.length <= 10;

    var tb = $("rows");
    tb.textContent = "";
    o.tablo.forEach(function (r) {
      var tr = document.createElement("tr");
      cell(tr, r.sayfa);
      cell(tr, r.ogrenci_no);
      cell(tr, r.tc, r.tc_gecerli ? "" : "bad");
      if (r.okundu === false) cell(tr, "okunmadı", "bad");
      else cell(tr, r.cevap);
      cell(tr, r.uyari || "", r.uyari ? "warn" : "");
      tb.appendChild(tr);
    });
    $("cut").textContent = "Tablo ilk " + o.tablo.length + " sayfayı gösterir; tamamı indirilen dosyalardadır.";
    show("cut", o.tablo_kesildi);
  }

  $("go").addEventListener("click", function () { if (file && !busy) upload(); });
  $("again").addEventListener("click", function () {
    file = null; input.value = "";
    $("drop-title").textContent = "PDF dosyasını buraya bırakın";
    $("drop-sub").textContent = "veya seçmek için tıklayın";
    $("go").disabled = true;
    show("result", false);
    show("upload", true);
  });

  fetch("/api/config").then(function (r) { return r.json(); }).then(function (c) {
    maxMb = c.azami_mb;
    $("note").textContent = "Azami dosya boyutu " + maxMb + " MB. Dosyalar " + c.saklama_dk +
      " dakika sonra sunucudan silinir.";
  }).catch(function () { /* varsayılanlarla devam */ });
})();
