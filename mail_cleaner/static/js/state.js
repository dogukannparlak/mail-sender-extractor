// Kategori değerleri (bulten, promosyon, ...) verinin parçası; görünen adı çeviriden gelir.
const CATEGORY_LABELS = Object.fromEntries(
  ['bulten', 'promosyon', 'bildirim', 'kisisel', 'spam'].map(category => [category, t('category.' + category)]));
const DIALOG_LIST_LIMIT = 8;
const DELETE_LABEL = t('action.trash_selected');
const UNSUB_LABEL = t('action.unsubscribe_selected');
// Abonelikten çıkış yalnız çıkış bağlantısı (List-Unsubscribe) okunabilen göndericilerde sunulur.
const canUnsubscribe = g => g.baglanti === true && g.cikildi !== true;

const state = {
  accounts: [],
  pending: [],
  sharedClient: false,
  account: null,
  accountVersion: 0,
  data: null,
  sortMode: 'count_desc',
  scope: document.getElementById('scopeSelect')?.value || 'inbox',  // varsayılan .env'deki DEFAULT_SCOPE
  viewMode: 'address',
  categoryFilters: [],  // seçili kategoriler; boş = hepsi
  searchText: '',
  linkFilter: '',  // '' (tümü) | 'with' (çıkış bağlantısı olanlar) | 'without' (olmayanlar)
  quietMonths: 0,  // > 0: son maili en az bu kadar ay önce olanlar ("X aydır yazmayanlar")
  minPerWeek: 0,  // > 0: haftada en az bu kadar mail atanlar
  protectedList: { adresler: [], alanlar: [] },
  // Seçim DOM'da değil burada tutulur; liste yeniden çizilince (sıralama, görünüm, filtre) kaybolmasın.
  selected: new Set(),
  // Tarama, taşıma, geri alma ya da abonelik işlemi sürerken işlem butonları kapalı kalır.
  busy: false,
  openPanels: new Set(),
  previewCache: new Map(),
};

const $ = id => document.getElementById(id);

