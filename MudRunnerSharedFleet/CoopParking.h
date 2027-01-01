/* Native parking, Steam 9640861. Entries are owned by the transmitting
 * member. A publication lasts until that particular truck is taken, towed,
 * reconfigured or returned. No second socket and no periodic pose stream. */
enum { PER_DRIVER = 128, MAX_PARKED = MAX_PEERS * PER_DRIVER };
typedef struct {
    uint64_t publication;
    uint16_t ids[RIG_PARTS];
    uint32_t revision;
} Listing;
typedef struct {
    SteamId lobby, member;
    uint64_t epoch;
    uint32_t format, count;
    Listing entries[PER_DRIVER];
} Catalog;
enum { SERVICE_IDLE_MS = 750 };
typedef struct {
    Levels last;
    Pose observed_pose[RIG_PARTS];
    ULONGLONG changed_at, moved_at;
    bool rebuilt;
} LocalService;
static LocalService local_service[PER_DRIVER], next_service[PER_DRIVER];
typedef struct {
    SteamId peer;
    uint64_t epoch;
    Listing entry;
    void *parts[RIG_PARTS];
    uint16_t ids[RIG_PARTS];
    HiddenTruck hidden[RIG_PARTS];
    bool seen, towed;
    Levels initial, observed;
    ULONGLONG changed_at, catalog_deadline;
} Parked;
typedef struct {
    SteamId peer;
    uint64_t epoch, publication, until;
    void *waiting_in;
    uint16_t waiting_id, owner_id;
    bool recall;
} SeatChange;
static const char catalog_key[] = "mudrunner_fleet_9640861_14_cars";
static Catalog published, catalogs[MAX_PEERS];
static SteamId unreadable[MAX_MEMBERS];
static size_t unreadable_count;
static Parked mirrors[MAX_PARKED];
typedef struct { SteamId peer; uint64_t publication, after; } LoadRetry;
static LoadRetry retries[MAX_PARKED];
static size_t mirror_count;
/* The driver tree only lists selectable cabs. Remember local trailers
 * observed on one of those cabs, never a borrowed or remote replica. */
typedef struct { void *truck, *model; uint16_t id; } LocalTrailer;
static LocalTrailer local_trailers[PER_DRIVER];
static SeatChange pending_seat;
static Fleet *transaction(SteamId peer, unsigned channel);
static bool matching_rig(const Fleet *loan, const RigState *rig);
_Static_assert(4 * ((sizeof(Catalog)+2)/3)+1 <= METADATA_BYTES, "Steam catalog size");

static void reset_parking(void) {
    memset(local_trailers,0,sizeof local_trailers);
    memset(local_service,0,sizeof local_service);
    memset(&published, 0, sizeof published);
    memset(catalogs, 0, sizeof catalogs);
    memset(mirrors, 0, sizeof mirrors);
    memset(retries, 0, sizeof retries);
    mirror_count = 0;
    pending_seat = (SeatChange){0};
}

static Parked *mirror_for(const void *truck) {
    if (!truck || !mirror_count || !session.world || session.world != game_world()) return NULL;
    for (size_t i = 0; i < mirror_count; ++i) {
        Parked *m = &mirrors[i];
        for (unsigned j = 0; j < RIG_PARTS; ++j)
            if (m->parts[j] == truck && truck_id(truck) == m->ids[j]) return m;
    }
    return NULL;
}

static bool is_parked_copy(const void *truck) {
    return mirror_for(truck) != NULL;
}

static Parked *by_publication(SteamId peer, uint64_t publication) {
    for (size_t i = 0; i < mirror_count; ++i)
        if (mirrors[i].peer == peer && mirrors[i].entry.publication == publication)
            return &mirrors[i];
    return NULL;
}

static bool original_pending(SteamId peer, uint16_t id) {
    for (size_t i = 0; i < MAX_LOANS; ++i) {
        const Fleet *loan = &session.loans[i];
        if (loan->peer == peer && loan->originals[0] == id &&
            (loan->phase == REQUESTING || loan->phase == BORROWED || loan->phase == RETURNING))
            return true;
    }
    return false;
}

static bool intact(const Parked *m) {
    return m && present_part(m->parts[TRACTOR], m->ids[TRACTOR]) &&
        (m->entry.ids[TRAILER] == INVALID_TRUCK || present_part(m->parts[TRAILER], m->ids[TRAILER]));
}

/* Sample the actual values after the game has clamped them. Keep these
 * pointers locally for identity checks only. They never enter a packet. */
static bool read_levels(void *cab, void *trailer, Levels *out) {
    memset(out,0,sizeof *out);
    for (unsigned j=0; j<RIG_PARTS; ++j) {
        void *truck = j == TRACTOR ? cab : trailer;
        if (!truck) continue;
        PartLevels *p = &out->parts[j];
        p->damage = FIELD(uint32_t,truck,0xc8);
        const Vector *addons = (const Vector *)((const char *)truck+0x150);
        size_t count = vector_size(addons->begin,addons->end);
        if (count > MAX_ADDONS || (!count && addons->begin != addons->end)) return false;
        for (size_t i=0; i<=count; ++i) {
            void *model = i ? addons->begin[i-1] : FIELD(void *,truck,0x10);
            if (!model) return false;
            Supplies *s = &p->stores[i];
            s->model = model;
            s->fuel = FIELD(float,model,0x3e8);
            s->repair = FIELD(uint32_t,model,0x3f0);
            if (!isfinite(s->fuel) || s->fuel < 0) return false;
        }
    }
    return true;
}

static void remember_levels(Parked *m) {
    if (read_levels(m->parts[0],m->parts[1],&m->initial)) m->observed = m->initial;
    else memset(&m->initial,0,sizeof m->initial);
    m->changed_at = 0;
}

/* A new pour or repair can begin while the owner grants the truck. */
static bool service_in_progress(Fleet *loan, ULONGLONG now) {
    Levels levels;
    if (!read_levels(loan->proxy[0],loan->proxy[1],&levels)) return false;
    if (memcmp(&loan->snapshot,&levels,sizeof levels)) {
        loan->snapshot = levels;
        loan->changed_at = now;
    }
    return now - loan->changed_at < SERVICE_IDLE_MS;
}

static bool service_changed(Parked *m, ULONGLONG now) {
    Levels current;
    if (!OPTION(MAINTAIN) || !m->initial.parts[0].stores[0].model ||
        !read_levels(m->parts[0],m->parts[1],&current)) return false;
    for (unsigned j=0; j<RIG_PARTS; ++j)
        for (unsigned i=0; i<=MAX_ADDONS; ++i)
            if (m->initial.parts[j].stores[i].model != current.parts[j].stores[i].model)
                return false;
    if (memcmp(&m->observed,&current,sizeof current)) {
        m->observed = current;
        m->changed_at = now;
    }
    return memcmp(&m->initial,&current,sizeof current) != 0;
}

static uint32_t adjusted_count(uint32_t value, uint32_t before, uint32_t after) {
    int64_t total = (int64_t)value + after - before;
    return total <= 0 ? 0 : total > UINT32_MAX ? UINT32_MAX : (uint32_t)total;
}

/* Preserve only the change made on this computer since parking. Other
 * fields use the owner's fresh offer. apply_resources enforces local caps. */
static void merge_service(const Parked *m, RigState *state) {
    for (unsigned j=0; j<RIG_PARTS; ++j) {
        if (!m->parts[j]) continue;
        TruckState *part = &state->parts[j];
        const PartLevels *a = &m->initial.parts[j], *b = &m->observed.parts[j];
        part->damage = adjusted_count(part->damage,a->damage,b->damage);
        for (unsigned i=0; i<=part->addon_count; ++i) {
            float *fuel = i ? &part->addons[i-1].fuel : &part->fuel;
            uint32_t *repair = i ? &part->addons[i-1].repair : &part->repair;
            float delta = b->stores[i].fuel - a->stores[i].fuel;
            if (delta) *fuel = fmaxf(0.0f,*fuel+delta);
            *repair = adjusted_count(*repair,a->stores[i].repair,b->stores[i].repair);
        }
    }
}

static bool external_hitch(void *primary, void *companion) {
    /* Only a joint to a different rig counts. An original cab and its
     * own trailer normally remain coupled while parked. */
    void *parts[] = {primary,companion};
    for (unsigned j=0; j<RIG_PARTS; ++j) {
        void *part = parts[j];
        if (!part) continue;
        void *front = FIELD(void *,part,0x618);
        void *rear = FIELD(void *,part,0x620);
        if (front && front != parts[1-j] && present(front) && FIELD(void *,front,0x620)==part) return true;
        if (rear && rear != parts[1-j] && present(rear) && FIELD(void *,rear,0x618)==part) return true;
    }
    return false;
}

static bool tow_started(const Parked *m) {
    return intact(m) && (m->towed || external_hitch(m->parts[0],m->parts[1]) || !winch_free(m->parts[TRACTOR]) ||
                         (m->parts[TRAILER] && !winch_free(m->parts[TRAILER])));
}

/* Invalidate only the local copy. No Steam call is made inside the native
 * solver. A short attach/release must publish a new pose on the next tick. */
static void invalidate_parking(void *truck) {
    uint16_t id = truck_id(truck);
    if (id == INVALID_TRUCK) return;
    for (unsigned i=0; i<published.count; ++i) {
        Listing *entry = &published.entries[i];
        if (entry->ids[0] == id || entry->ids[1] == id) {
            entry->publication = 0;
            next_poll = 0;
            break;
        }
    }
}

static bool cart_in_use(const void *truck) {
    const Fleet *loan = find_truck(truck,true);
    return loan && reserved_cart(loan);
}

/* Called only on success at the exit of the stock attachment routine.
 * The native rope and both chosen sockets remain exactly as created. */
__declspec(dllexport) void FleetWinch(void *source) {
    if (!session.world || session.world != game_world() || !session.driver ||
        GLOBAL(void *,0xbb8228) != session.driver || access_disabled || !present(source)) return;
    void *other = FIELD(void *,source,0x6d8);
    if (!present(other) || FIELD(void *,other,0x6d8) != source) return;
    if (cart_in_use(source) || cart_in_use(other)) {
        void *initiator=FIELD(void *,source,0x6b8)?source:other;
        PROC(void (*)(void *,unsigned),0x8a5670)(initiator,1);
        return;
    }
#ifdef COOP_PANEL
    if (!OPTION(TOW) && (mirror_for(source) || mirror_for(other))) {
        void *initiator=FIELD(void *,source,0x6b8)?source:other;
        PROC(void (*)(void *,unsigned),0x8a5670)(initiator,1);
        show_notice(L"Лебёдка за свободный транспорт отключена в F5",2500);
        return;
    }
#endif
    void *ends[] = {source,other};
    for (unsigned i=0; i<2; ++i) {
        Parked *m = mirror_for(ends[i]);
        if (m) {
            m->towed = true;
            next_poll = 0;
        } else {
            invalidate_parking(ends[i]);
        }
    }
}

/* Only mark a completed two-way joint, including a hitch released
 * again before the next lobby poll. Failed attempts never claim a loan. */
static void observe_hitch(void *tractor, void *part);
__declspec(dllexport) void FleetHitch(void *tractor, void *trailer) {
    if (!session.world || session.world != game_world() || !session.driver ||
        GLOBAL(void *,0xbb8228) != session.driver || access_disabled ||
        !present(tractor) || !present(trailer) ||
        FIELD(void *,tractor,0x620) != trailer || FIELD(void *,trailer,0x618) != tractor) return;
    if (cart_in_use(trailer)) {
        detach_trailer(tractor);
        return;
    }
    Parked *m = mirror_for(trailer);
    if (m && !OPTION(HITCH)) {
        detach_trailer(tractor);
        show_notice(L"Сцепка с прицепом напарника отключена в F5",2500);
        return;
    }
    if (m) m->towed = true;
    else {
        observe_hitch(tractor,trailer);
        invalidate_parking(trailer);
    }
    invalidate_parking(tractor);
    next_poll = 0;
}

static void forget_mirror(Parked *m) {
    *m = mirrors[--mirror_count];
    mirrors[mirror_count] = (Parked){0};
}

static void discard_mirror(void *network, Parked *m) {
    Fleet temporary = {0};
    memcpy(temporary.proxy, m->parts, sizeof temporary.proxy);
    memcpy(temporary.aliases, m->ids, sizeof temporary.aliases);
    retire_proxy(&temporary);
    for (unsigned j = 0; j < RIG_PARTS; ++j)
        show_parked_model(network, &m->hidden[j]);
    forget_mirror(m);
}

static void close_parking(void *network) {
    while (mirror_count) discard_mirror(network, &mirrors[mirror_count-1]);
    if (session.steam.matchmaking && session.steam.lobby)
        session.steam.set(session.steam.matchmaking, session.steam.lobby, catalog_key, "");
}

/* Keep ordinary ownership for serialization, objectives and unlocks. Only
 * interactive selectors treat shared objects as already unlocked. */
__declspec(dllexport) unsigned FleetOwns(void *driver, void *truck, unsigned usage) {
    if (!game) game = (uintptr_t)GetModuleHandleW(NULL);
    if (!driver || !truck) return 0;
    if (driver == session.driver && session.world && session.world == game_world()) {
        if (find_truck(truck, true)) return usage;
        const Fleet *temporary = find_truck(truck, false);
        /* Keep a returning vehicle selectable on the map. A new rope must
         * wait for acknowledgement, but a seat click can already be queued. */
        if (temporary && temporary->phase == RETURNING) return usage != 0;
        if (mirror_for(truck) || temporary) return 1;
    }
    return PROC(bool (*)(void *, void *), 0x13570)(driver, truck);
}

static bool same_place(const float *a, const float *b) {
    float x = a[0]-b[0], y = a[1]-b[1], z = a[2]-b[2];
    return x*x + y*y + z*z < 4.0f;
}

/* At the shared garage start there is no mirror while our own truck
 * occupies the spawn. Suppress the overlapping silhouette only while
 * the matching, locally owned vehicle is still there. */
static bool occupied_start_marker(const char *asset,const float *pose) {
    const Vector *list=truck_list();
    size_t count=vector_size(list->begin,list->end);
    for (size_t i=0;i<count;++i) {
        void *truck=list->begin[i];
        if (!truck || !owned_by_driver(session.driver,truck)) continue;
        const char *model=FIELD(const char *,truck,0x10);
        Pose at;
        if (!model || !FIELD(void *,model,0x58) || !read_truck_pose(truck,at)) continue;
        float x=at[12]-pose[12],y=at[13]-pose[13],z=at[14]-pose[14];
        if (!(x*x+z*z<1.f && y*y<2.25f)) continue;
        char name[64];
        if (!asset || (copy_asset(name,(const String *)(model+0x3a8)) && !strcmp(asset,name))) return true;
    }
    return false;
}

__declspec(dllexport) unsigned FleetSkipMarker(const char *asset, const float *pose) {
#ifdef COOP_PANEL
    if(running!=EXTENDED)return 0;
#endif
    if (!game || !session.world || session.world != game_world() || GLOBAL(uint8_t, 0xb7afbe))
        return 0;
    void *network = GLOBAL(void *, 0xbae098);
    if (!network || FIELD(SteamId, network, 0xf0) != session.steam.lobby) return 0;
    if (OPTION(PARKING) && session.driver && !access_disabled && occupied_start_marker(asset,pose)) return 1;
    for (size_t i = 0; i < mirror_count; ++i) {
        const Parked *m = &mirrors[i];
        for (unsigned j = 0; j < RIG_PARTS; ++j) {
            void *truck = m->parts[j];
            if (!present_part(truck, m->ids[j])) continue;
            char name[64];
            Pose at;
            const char *model = FIELD(const char *, truck, 0x10);
            if (model && (!asset || (copy_asset(name, (const String *)(model+0x3a8)) && !strcmp(asset,name))) &&
                read_truck_pose(truck, at) && same_place(at+12, pose+12)) return 1;
        }
    }
    /* A mirror leaves the parking table when its driver takes the seat. */
    for (size_t i = 0; i < MAX_LOANS; ++i) {
        const Fleet *loan = &session.loans[i];
        if (loan->phase != BORROWED) continue;
        for (unsigned j = 0; j < RIG_PARTS; ++j) {
            void *truck = loan->proxy[j];
            if (!truck || !present_part(truck, loan->aliases[j])) continue;
            if (asset && strcmp(asset,loan->original.parts[j].asset)) continue;
            Pose at;
            if (read_truck_pose(truck,at) && same_place(at+12,pose+12)) return 1;
        }
    }
    for (unsigned i = 0; i < MAX_PEERS; ++i) {
        SteamId peer = 0;
        PROC(void *(*)(void *, SteamId *, unsigned), 0x797dd0)(network, &peer, i);
        const Vector *trucks = remote_trucks(network, peer);
        if (!trucks) continue;
        size_t count = vector_size(trucks->begin, trucks->end);
        for (size_t j = 0; j < count; ++j) {
            const char *record = trucks->begin[j];
            char name[64];
            if (record && FIELD(void *, record, 0x170) &&
                same_place((const float *)(record + 0xc4), pose + 12) &&
                (asset ? (copy_asset(name, (const String *)(record + 8)) && !strcmp(asset, name))
                       : FIELD(uint8_t, record, NET_HIDDEN))) return 1;
        }
    }
    return 0;
}

static bool read_catalog(SteamId member, Catalog *out) {
    const Steam *s = &session.steam;
    const char *wire = s->get(s->matchmaking, s->lobby, member, catalog_key);
    size_t n = wire ? strnlen(wire, METADATA_BYTES) : 0;
    DWORD size = sizeof *out;
    if (!n || n >= METADATA_BYTES || n % 4 ||
        !CryptStringToBinaryA(wire, (DWORD)n, CRYPT_STRING_BASE64 | CRYPT_STRING_STRICT,
                              (BYTE *)out, &size, NULL, NULL) ||
        size < offsetof(Catalog,entries) || out->format != version || out->member != member ||
        out->lobby != s->lobby || !out->epoch || out->count > PER_DRIVER ||
        size != offsetof(Catalog,entries) + out->count * sizeof(Listing)) return false;
    for (unsigned i = 0; i < out->count; ++i) {
        const Listing *a = &out->entries[i];
        if (!a->publication || a->ids[TRACTOR] == INVALID_TRUCK || a->ids[0] == a->ids[1]) return false;
        for (unsigned j = 0; j < i; ++j) {
            const Listing *b = &out->entries[j];
            if (a->publication == b->publication || a->ids[0] == b->ids[0] || a->ids[0] == b->ids[1] ||
                (a->ids[1] != INVALID_TRUCK && (a->ids[1] == b->ids[0] || a->ids[1] == b->ids[1])))
                return false;
        }
    }
    return true;
}

static void discover_parking(const SteamId *members, size_t count) {
    trusted_count = 0;
    unreadable_count = 0;
    if (access_disabled) return;
    for (size_t i = 0; i < count && trusted_count < MAX_PEERS; ++i) {
        SteamId member = members[i];
        if (member == session.steam.self || (member >> 32) != UINT32_C(0x01100001) || !(uint32_t)member)
            continue;
        if (read_catalog(member, &catalogs[trusted_count]))
            trusted[trusted_count++] = member;
        else
            unreadable[unreadable_count++] = member;
    }
}

static uint64_t participant_epoch(SteamId peer) {
    for (size_t i = 0; i < trusted_count; ++i)
        if (trusted[i] == peer) return catalogs[i].epoch;
    return 0;
}

static bool parking_participant(SteamId peer) {
    const Fleet *slot = transaction(peer,GIVE_SEAT);
    if (access_disabled || !slot || !slot->greeted || slot->missing_since ||
        !slot->peer_epoch || slot->peer_epoch != participant_epoch(peer)) return false;
    /* A withdrawal or rejoin can arrive between roster polls. Consult the
     * current lobby record before answering either native dialog. */
    Catalog current;
    return read_catalog(peer,&current) && current.epoch == slot->peer_epoch;
}

static const Listing *listing_for(const Catalog *list, uint16_t id) {
    for (unsigned i = 0; i < list->count; ++i)
        if (list->entries[i].ids[TRACTOR] == id) return &list->entries[i];
    return NULL;
}

static bool trailer_record(const LocalTrailer *record, void *truck) {
    return record->truck == truck && record->model == FIELD(void *,truck,0x10) &&
           record->id == truck_id(truck);
}

static void observe_driver_hitch(void *driver, void *tractor, void *part) {
    if (!part || !present(part) || FIELD(void *,part,0x618)!=tractor ||
        !owned_by_driver(driver,tractor) || !standalone_trailer(part) ||
        mirror_for(tractor) || mirror_for(part) || find_truck(tractor,false) ||
        find_truck(part,false) || truck_id(part)==INVALID_TRUCK) return;
    LocalTrailer *slot=NULL;
    for (unsigned i=0; i<PER_DRIVER; ++i) {
        LocalTrailer *r=&local_trailers[i];
        if (trailer_record(r,part)) return;
        if (r->truck && !present(r->truck)) *r=(LocalTrailer){0};
        if (!slot && !r->truck) slot=r;
    }
    if (slot) *slot=(LocalTrailer){part,FIELD(void *,part,0x10),truck_id(part)};
}

static void observe_hitch(void *tractor, void *part) {
    observe_driver_hitch(session.driver,tractor,part);
}

static bool known_trailer(void *truck) {
    for (unsigned i=0; i<PER_DRIVER; ++i)
        if (trailer_record(&local_trailers[i],truck)) return true;
    return false;
}

static bool shareable(void *truck) {
    if (!truck || FIELD(void *, session.driver, 0x10) == truck || FIELD(void *, truck, 0x618) ||
        (!owned_by_driver(session.driver, truck) && !known_trailer(truck)) ||
        find_truck(truck, true) || find_truck(truck, false) ||
        mirror_for(truck) || !winch_free(truck) || truck_id(truck) == INVALID_TRUCK) return false;
    if (standalone_trailer(truck)) return !FIELD(void *,truck,0x620);
    const void *engine = FIELD(void *, truck, 0x18);
    if (!engine || (uintptr_t)FIELD(void *,engine,0x70) <= (uintptr_t)FIELD(void *,engine,0x68) + 8) return false;
    void *trailer = FIELD(void *, truck, 0x620);
    return !trailer || (present(trailer) && winch_free(trailer) && FIELD(void *, trailer, 0x618) == truck &&
        !FIELD(void *, trailer, 0x620) && !find_truck(trailer, true) && !find_truck(trailer, false) &&
        !mirror_for(trailer) && truck_id(trailer) != INVALID_TRUCK);
}

static void *parked_local(uint16_t id, uint64_t publication) {
    const Listing *entry = listing_for(&published, id);
    if (!OPTION(SHARE) || !entry || entry->publication != publication || access_disabled) return NULL;
    Vector *trucks = truck_list();
    size_t count = vector_size(trucks->begin, trucks->end);
    for (size_t i = 0; i < count; ++i) {
        void *truck = trucks->begin[i];
        if (truck_id(truck) == id && shareable(truck) &&
            truck_id(FIELD(void *, truck, 0x620)) == entry->ids[TRAILER]) return truck;
    }
    return NULL;
}

/* A released truck may coast or pivot after the winch callback. Ignore
 * suspension jitter and compare with the last significant observation,
 * so a series of small steps can still trigger a final update. */
static bool moved_on_stand(const float *a, const float *b) {
    for (unsigned i=0; i<12; ++i)
        if (fabsf(a[i]-b[i]) > 0.01f) return true;
    float x=a[12]-b[12], y=a[13]-b[13], z=a[14]-b[14];
    return x*x+y*y+z*z > 0.0025f;
}

/* Keep the borrower's physics authoritative during the last short roll.
 * A slope or oscillating suspension must not reserve the owner's cab forever. */
static bool settling_after_tow(Fleet *loan, ULONGLONG now) {
    bool first = !loan->released_at;
    if (first) loan->released_at = loan->last_motion = now;
    if (now - loan->released_at >= 3000) return false;
    for (unsigned j=0; j<RIG_PARTS; ++j) {
        if (!loan->proxy[j]) continue;
        Pose current;
        if (!read_truck_pose(loan->proxy[j],current)) return true;
        if (first || moved_on_stand(current,loan->release_pose[j])) {
            memcpy(loan->release_pose[j],current,sizeof current);
            loan->last_motion = now;
        }
    }
    return now - loan->last_motion < 300;
}

static void observe_parked_pose(LocalService *watch, void *truck, unsigned part, ULONGLONG now) {
    Pose current;
    if (truck && read_truck_pose(truck,current) && moved_on_stand(current,watch->observed_pose[part])) {
        memcpy(watch->observed_pose[part],current,sizeof current);
        watch->moved_at=now;
    }
}

/* The Steam sender supplies its own identity. The catalog is committed
 * after the two versioned part records so a mixed rig is never accepted. */
static bool post_parked(void *truck, void *trailer, Listing *entry, LocalService *watch, const Levels *levels) {
    RigState rig;
    if (!capture_rig(truck, trailer, &rig)) return false;
    uint64_t publication = entry->publication ? entry->publication : random_ticket();
    if (!publication) return false;
    entry->publication = publication;
    Fleet notice = {.peer = (SteamId)entry->ids[0] + 1, .channel = CHANNELS, .intent = SEAT,
        .nonce = session.epoch, .peer_nonce = session.steam.lobby, .ticket = publication,
        .publication = publication, .revision = entry->revision, .aliases = {INVALID_TRUCK, INVALID_TRUCK}};
    memcpy(notice.originals, entry->ids, sizeof notice.originals);
    publish(&notice, PARK, &rig);
    *watch = (LocalService){.last=*levels};
    for (unsigned j=0; j<RIG_PARTS; ++j)
        memcpy(watch->observed_pose[j],rig.parts[j].pose,sizeof(Pose));
    return true;
}

static void publish_parking(ULONGLONG now) {
    const Steam *s = &session.steam;
    if (access_disabled) {
        if (published.epoch) s->set(s->matchmaking, s->lobby, catalog_key, "");
        published = (Catalog){0};
        return;
    }
    Catalog next = {.lobby = s->lobby, .member = s->self, .epoch = session.epoch, .format = version};
    const Vector *list = truck_list();
    size_t count = vector_size(list->begin, list->end);
    for (unsigned i=0; i<PER_DRIVER; ++i) {
        LocalTrailer *r=&local_trailers[i];
        if (r->truck && (!present(r->truck) || !trailer_record(r,r->truck)))
            *r=(LocalTrailer){0};
    }
    for (size_t i=0; i<count; ++i) {
        void *tractor=list->begin[i];
        if (tractor) observe_hitch(tractor,FIELD(void *,tractor,0x620));
    }
    for (size_t i = 0; OPTION(SHARE) && trusted_count && i < count && next.count < PER_DRIVER; ++i) {
        void *truck = list->begin[i];
        if (!shareable(truck)) continue;
        void *trailer = FIELD(void *, truck, 0x620);
        Listing entry = {.ids = {truck_id(truck), truck_id(trailer)}};
        const Listing *last = listing_for(&published, entry.ids[0]);
        LocalService *watch = &next_service[next.count];
        Levels current;
        if (!read_levels(truck,trailer,&current)) continue;
        if (last && last->publication && last->ids[1] == entry.ids[1]) {
            entry = *last;
            *watch = local_service[last - published.entries];
            observe_parked_pose(watch,truck,TRACTOR,now);
            observe_parked_pose(watch,trailer,TRAILER,now);
            if (memcmp(&current,&watch->last,sizeof current)) {
                for (unsigned j=0; j<RIG_PARTS; ++j)
                    for (unsigned a=0; a<=MAX_ADDONS; ++a)
                        if (current.parts[j].stores[a].model != watch->last.parts[j].stores[a].model)
                            watch->rebuilt = true;
                watch->last = current;
                watch->changed_at = now;
            }
            if ((watch->changed_at && now - watch->changed_at >= SERVICE_IDLE_MS) ||
                (watch->moved_at && now - watch->moved_at >= SERVICE_IDLE_MS && !watch->changed_at)) {
                /* Finish a parked service action in one publication. The
                 * stable ticket keeps a simultaneous seat request valid. */
                if (watch->rebuilt) entry.publication = 0;
                ++entry.revision;
                if (!post_parked(truck,trailer,&entry,watch,&current)) entry = *last;
            }
        } else {
            if (!post_parked(truck,trailer,&entry,watch,&current)) continue;
        }
        next.entries[next.count++] = entry;
    }
    size_t size = offsetof(Catalog, entries) + next.count * sizeof(Listing);
    if (!memcmp(&next, &published, size)) {
        memcpy(local_service,next_service,next.count*sizeof *local_service);
        return;
    }
    char encoded[METADATA_BYTES];
    DWORD length = sizeof encoded;
    if (!CryptBinaryToStringA((const BYTE *)&next, (DWORD)size, CRYPT_STRING_BASE64 | CRYPT_STRING_NOCRLF, encoded, &length))
        return;
    s->set(s->matchmaking, s->lobby, catalog_key, encoded);
    published = next;
    memcpy(local_service,next_service,next.count*sizeof *local_service);
}

static void hide_duplicate(void *network, Parked *m) {
    for (unsigned j = 0; j < RIG_PARTS; ++j) {
        uint16_t id = m->entry.ids[j];
        if (id == INVALID_TRUCK) continue;
        void **slot = remote_slot(remote_trucks(network, m->peer), id);
        void *model = slot ? FIELD(void *, *slot, 0x170) : NULL;
        if (model && (model != m->hidden[j].model || FIELD(void *, model, 0x58)))
            hide_parked_model(network, &m->hidden[j], m->peer, id);
    }
}

static bool read_parked(const Catalog *catalog, const Listing *entry, RigState *rig) {
    Message packet;
    if (!receive_part(catalog->member, (SteamId)entry->ids[0]+1, TRACTOR, CHANNELS, &packet) ||
        packet.message != PARK || packet.epoch != catalog->epoch || packet.sender != catalog->epoch ||
        packet.receiver != session.steam.lobby ||
        packet.ticket != entry->publication || packet.publication != entry->publication ||
        packet.revision != entry->revision ||
        memcmp(packet.originals, entry->ids, sizeof packet.originals) || !receive_rig(&packet, rig) ||
        rig->coupled != (entry->ids[TRAILER] != INVALID_TRUCK)) return false;
    return true;
}

/* MudRunner can assign both players the exact same parking slot. Spawning
 * the second rigid body there can wreck BOTH vehicles before a seat change.
 * Keep the owner's position authoritative and let LoadRetry try again. */
static bool parking_overlap(const float *a, const float *b) {
    float x=a[12]-b[12], y=a[13]-b[13], z=a[14]-b[14];
    return y*y < 9.0f && x*x+z*z < 6.25f;
}

/* Several stock trailer origins lie inside the tractor. Compare the
 * midpoint of the outer axles from classes/trucks for trailers where
 * that offset exceeds the 2.5 m parking radius. Never
 * change the actual pose used by the loader or the network. */
static void parking_center(Pose at, const char *asset) {
    static const struct { const char *name; float x; } centers[] = {
        {"trailer_cart",-5.1455f}, {"trailer_cistern",-5.8645f},
        {"trailer_cistern_cart",-6.5035f}, {"trailer_gaz",-4.928f},
        {"trailer_kraz_cart",-10.8795f}, {"trailer_maz_platform",-11.6815f},
        {"trailer_short_cart",-6.292f}, {"trailer_tent",-6.204f},
        {"trailer_utility_cart",-6.292f}, {"trailer_utility",-6.204f},
        /* Valley inherits the front axle at -4.545 from trailer_short_cart. */
        {"trailer_medium_cart",-6.877f},
        {"maintainer_saddle",-4.688f}, {"pacific_trailer_cart",-2.652f},
        {"us_semitrailer_cistern",-5.2245f}, {"us_truck_platform_01",-11.661f}
    };
    for (size_t i=0; i<sizeof centers/sizeof centers[0]; ++i) {
        if (strcmp(asset,centers[i].name)) continue;
        for (unsigned j=0; j<3; ++j) at[12+j] += at[j]*centers[i].x;
        return;
    }
}

static bool parking_blocked(const RigState *rig) {
    Pose centers[RIG_PARTS];
    unsigned parts = rig->coupled ? 2 : 1;
    for (unsigned j=0; j<parts; ++j) {
        memcpy(centers[j],rig->parts[j].pose,sizeof(Pose));
        parking_center(centers[j],rig->parts[j].asset);
    }
    const Vector *list = truck_list();
    size_t count = vector_size(list->begin,list->end);
    for (size_t i=0; i<count; ++i) {
        void *truck=list->begin[i];
        Pose at;
        if (!truck || !read_truck_pose(truck,at)) continue;
        char asset[64];
        void *model = FIELD(void *, truck, 0x10);
        if (model && copy_asset(asset,(const String *)((uintptr_t)model + 0x3a8)))
            parking_center(at,asset);
        for (unsigned j=0; j<parts; ++j)
            if (parking_overlap(at,centers[j])) return true;
    }
    return false;
}

/* Return the retry interval in milliseconds, or zero when ready. */
static unsigned load_mirror(void *network, const Catalog *catalog, const Listing *entry, bool repeated) {
    enum { LOAD_FAILED_MS = 2500 };
    RigState rig;
    if (mirror_count >= MAX_PARKED) return LOAD_FAILED_MS;
    if (!read_parked(catalog,entry,&rig)) {
        /* A split rig reuses its cab key. Steam can expose the new ticket
         * before replacing the old coupled record. Back off on repeats. */
        return repeated ? 500 : 200;
    }
    if (parking_blocked(&rig)) return 500;
    Parked *m = &mirrors[mirror_count++];
    *m = (Parked){.peer = catalog->member, .epoch = catalog->epoch, .entry = *entry,
                  .ids = {INVALID_TRUCK,INVALID_TRUCK}, .seen = true};
    hide_duplicate(network, m);
    for (unsigned j = 0; j < RIG_PARTS; ++j) {
        if (entry->ids[j] == INVALID_TRUCK) continue;
        void *part = create_truck(&rig.parts[j]);
        if (!part) {
            discard_mirror(network,m);
            return LOAD_FAILED_MS;
        }
        m->parts[j] = part;
        m->ids[j] = truck_id(part);
    }
    if (rig.coupled && !connect_trailer(m->parts[0], m->parts[1], &rig.hitch)) {
        discard_mirror(network,m);
        return LOAD_FAILED_MS;
    }
    remember_levels(m);
    return 0;
}

/* During the RETURN round trip the cab stays where the driver left it.
 * Reuse the same native objects and their local IDs if the owner accepted
 * the same rig. Rebuild only if the owner changed the configuration. */
/* A body change can alter the chassis limits. Compare the owner's reply
 * with the returned configuration, not the pre-garage offer. Check the
 * still-live model too before reusing its resource indices. */
static bool returned_configuration(const TruckState *sent, const TruckState *accepted, const TruckState *live) {
    return same_truck(sent,accepted) && same_mounts(sent,accepted) &&
        same_truck(live,accepted) && same_mounts(live,accepted);
}

static bool park_returned(Fleet *loan) {
    if (mirror_count >= MAX_PARKED || !loan->proxy[0]) return false;
    const Catalog *catalog = NULL;
    for (size_t i = 0; i < trusted_count; ++i)
        if (trusted[i] == loan->peer && catalogs[i].epoch == loan->peer_epoch)
            catalog = &catalogs[i];
    if (!catalog) return false;
    const Listing *entry = listing_for(catalog,loan->originals[0]);
    RigState accepted;
    if (!entry || entry->publication == loan->publication || memcmp(entry->ids,loan->originals,sizeof entry->ids) ||
        !read_parked(catalog, entry, &accepted) ||
        accepted.coupled != loan->returned.coupled) return false;
    for (unsigned j = 0; j < RIG_PARTS; ++j) {
        if (loan->originals[j] == INVALID_TRUCK) continue;
        TruckState live;
        if (!present_part(loan->proxy[j],loan->aliases[j]) || !winch_free(loan->proxy[j]) ||
            !capture(loan->proxy[j],&live) ||
            !returned_configuration(&loan->returned.parts[j],&accepted.parts[j],&live)) return false;
    }
    Parked *m = &mirrors[mirror_count++];
    *m = (Parked){.peer = loan->peer, .epoch = loan->peer_epoch, .entry = *entry, .seen = true};
    memcpy(m->parts,loan->proxy,sizeof m->parts);
    memcpy(m->ids,loan->aliases,sizeof m->ids);
    memcpy(m->hidden,loan->hidden,sizeof m->hidden);
    /* RETURN may be retried, but its snapshot is immutable. Carry forward
     * only changes made after that snapshot, once, against the new ticket. */
    RigState adjusted;
    bool carry = false;
    if (loan->have_snapshot) {
        m->initial = m->observed = loan->snapshot;
        carry = service_changed(m,GetTickCount64());
        if (carry) {
            adjusted = accepted;
            merge_service(m,&adjusted);
        }
    }
    memset(loan->proxy,0,sizeof loan->proxy);
    memset(loan->hidden,0,sizeof loan->hidden);
    for (unsigned j = 0; j < RIG_PARTS; ++j) {
        if (!m->parts[j]) continue;
        place_rig_part(m->parts[j],&accepted.parts[j],false);
        apply_resources(m->parts[j],&accepted.parts[j]);
    }
    remember_levels(m);
    if (carry) {
        for (unsigned j=0; j<RIG_PARTS; ++j)
            if (m->parts[j]) apply_resources(m->parts[j],&adjusted.parts[j]);
        service_changed(m,GetTickCount64());
    }
    return true;
}

static Fleet *claim_for(SteamId peer, uint64_t publication) {
    for (size_t i = 0; i < MAX_LOANS; ++i) {
        Fleet *loan = &session.loans[i];
        if (loan->peer == peer && loan->publication == publication &&
            (loan->phase == REQUESTING || loan->phase == BORROWED || loan->phase == RETURNING))
            return loan;
    }
    return NULL;
}

/* The Steam key includes the destination. A pending return to one player
 * must not reserve another player's seat or winch. */
static Fleet *available_transfer(SteamId peer, uint64_t epoch, unsigned intent) {
    unsigned channel = intent == SEAT ? TAKE_SEAT : TAKE_WINCH;
    for (unsigned i=0; i<2; ++i) {
        Fleet *loan = transaction(peer,channel);
        if (loan && loan->phase == IDLE && loan->greeted && loan->peer_epoch == epoch && !loan->missing_since)
            return loan;
        channel = channel == TAKE_SEAT ? TAKE_WINCH : TAKE_SEAT;
    }
    return NULL;
}

static bool request_truck(Parked *m, unsigned intent, ULONGLONG now) {
    Fleet *loan = available_transfer(m->peer,m->epoch,intent);
    if (!loan || !includes(trusted, trusted_count, m->peer) || !intact(m) ||
        (intent == SEAT && standalone_trailer(m->parts[0])) ||
        claim_for(m->peer,m->entry.publication)) return false;
    uint64_t ticket = random_ticket();
    if (!ticket) return false;
    loan->ticket = ticket;
    loan->publication = m->entry.publication;
    loan->revision = 0;
    loan->previous = FIELD(void *, session.driver, 0x10);
    loan->previous_id = truck_id(loan->previous);
    memcpy(loan->originals, m->entry.ids, sizeof loan->originals);
    loan->aliases[TRACTOR] = loan->aliases[TRAILER] = INVALID_TRUCK;
    loan->confirmed = false;
    loan->missing_state = false;
    loan->intent = intent;
    loan->since = now;
    loan->phase = REQUESTING;
    publish(loan,REQUEST,NULL);
    return true;
}

static void cancel_request(Fleet *loan, void *network) {
    if (pending_seat.peer == loan->peer && pending_seat.publication == loan->publication)
        pending_seat.until = 0;
    Parked *m = by_publication(loan->peer,loan->publication);
    if (m && (loan->intent == WINCH || tow_started(m))) discard_mirror(network,m);
}

static bool still_waiting(ULONGLONG now) {
    if (!OPTION(DRIVE) || !pending_seat.until || now >= pending_seat.until || access_disabled ||
        participant_epoch(pending_seat.peer) != pending_seat.epoch) return false;
    void *current = FIELD(void *,session.driver,0x10);
    return current == pending_seat.waiting_in && truck_id(current) == pending_seat.waiting_id;
}

static bool selected_offer(const Fleet *loan, ULONGLONG now) {
    return pending_seat.peer == loan->peer && pending_seat.epoch == loan->peer_epoch &&
        pending_seat.publication == loan->publication && still_waiting(now);
}

/* No second truck is created at handoff. The local object already selected by
 * the map, or physically attached via the player's exact sockets, changes role. */
static void accept_offer(Fleet *loan, void *network, const Message *packet, const RigState *rig, ULONGLONG now) {
    Parked *m = by_publication(loan->peer,loan->publication);
    RigState local;
    bool serviced = intact(m) && service_changed(m,now);
    if (loan->intent == SEAT && !selected_offer(loan,now) && !tow_started(m) && !serviced) {
        /* A later native selection superseded this one. Don't remove a cab
         * or force a switch in response to an outdated offer. */
        publish(loan,DECLINED,NULL);
        loan->phase = IDLE;
        return;
    }
    bool valid = intact(m) && !memcmp(m->entry.ids,packet->originals,sizeof packet->originals) &&
        includes(trusted,trusted_count,loan->peer) &&
        capture_rig(m->parts[0],m->parts[1],&local);
    if (valid) {
        loan->original = loan->returned = *rig;
        valid = matching_rig(loan,&local) && local.coupled == rig->coupled;
        for (unsigned j=0; valid && j<RIG_PARTS; ++j)
            if (m->parts[j] && !same_mounts(&local.parts[j], &rig->parts[j])) valid = false;
    }
    if (!valid) {
        if (selected_offer(loan,now)) pending_seat.until = 0;
        if (m) discard_mirror(network,m);
        publish(loan,DECLINED,NULL);
        loan->phase = IDLE;
        return;
    }
    /* Never use the departing loan as the player's save or disconnect seat.
     * Its object may have returned to the parked pool by that time. */
    const Fleet *old = present_part(loan->previous,loan->previous_id) ? find_truck(loan->previous,false) : NULL;
    if (old && old != loan) {
        loan->previous = old->previous;
        loan->previous_id = old->previous_id;
    }
    bool switching = loan->intent == SEAT && selected_offer(loan,now);
    bool towed = tow_started(m);
    loan->was_towed = towed;
    loan->released_at = 0;
    loan->changed_at = m->changed_at;
    if (serviced) {
        local = *rig;
        merge_service(m,&local);
        rig = &local;
    }
    memcpy(loan->proxy,m->parts,sizeof loan->proxy);
    memcpy(loan->aliases,m->ids,sizeof loan->aliases);
    memcpy(loan->hidden,m->hidden,sizeof loan->hidden);
    forget_mirror(m);
    loan->phase = BORROWED;
    loan->since = now;
    loan->capture_since = 0;
    for (unsigned j = 0; j < RIG_PARTS; ++j) {
        if (!loan->proxy[j]) continue;
        if (!towed && (switching || serviced))
            place_rig_part(loan->proxy[j],&rig->parts[j],false);
        apply_resources(loan->proxy[j],&rig->parts[j]);
    }
    loan->servicing = serviced && !switching && !towed &&
        read_levels(loan->proxy[0],loan->proxy[1],&loan->snapshot);
    if (switching && !pending_seat.recall) {
        pending_seat.until = 0;
        select_truck(loan->proxy[TRACTOR]);
        if (FIELD(void *,session.driver,0x10) != loan->proxy[TRACTOR]) {
            retire_proxy(loan);
            for (unsigned j=0; j<RIG_PARTS; ++j) show_parked_model(network,&loan->hidden[j]);
            loan->phase = IDLE;
            publish(loan, DECLINED, NULL);
            return;
        }
    }
    publish(loan,ACCEPTED,NULL);
}

static void finish_seat_change(ULONGLONG now) {
    if (!pending_seat.until) return;
    if (!still_waiting(now)) {
        pending_seat.until = 0;
        return;
    }
    /* A click during RETURN waits for the owner's next publication of
     * exactly this vehicle. Never substitute another rig of the same make. */
    if (!pending_seat.publication) {
        for (size_t i = 0; i < mirror_count; ++i) {
            const Parked *m = &mirrors[i];
            if (m->peer == pending_seat.peer && m->epoch == pending_seat.epoch &&
                m->entry.ids[TRACTOR] == pending_seat.owner_id) {
                pending_seat.publication = m->entry.publication;
                break;
            }
        }
        if (!pending_seat.publication) return;
    }
    if (claim_for(pending_seat.peer,pending_seat.publication)) return;
    Parked *m = by_publication(pending_seat.peer,pending_seat.publication);
    if (intact(m)) request_truck(m,SEAT,now);
    else pending_seat.until = 0;
}

/* Called from the original seat routine with the actual Truck*, after both
 * native ID searches. A true result defers the switch until ownership arrives. */
__declspec(dllexport) unsigned FleetSelectRemote(void *truck) {
    if (!session.world || session.world != game_world() || !session.driver ||
        GLOBAL(void *,0xbb8228) != session.driver) return 0;
    pending_seat.until = 0;
    if (find_truck(truck,true)) return 1;
    const Fleet *temporary = find_truck(truck,false);
    Parked *target = mirror_for(truck);
    bool returning = temporary && temporary->phase == RETURNING;
    if ((target || temporary) && !OPTION(DRIVE)) return 1;
    if (temporary && standalone_trailer(truck)) return 1;
    if (!target && !returning) {
        if (truck && !temporary && !access_disabled) invalidate_parking(truck);
        return 0;
    }
    if (access_disabled || standalone_trailer(truck) || (returning && temporary->proxy[TRACTOR] != truck) ||
        (target && (target->parts[TRACTOR] != truck || !intact(target)))) return 1;
    ULONGLONG now = GetTickCount64();
    void *current = FIELD(void *,session.driver,0x10);
    pending_seat = (SeatChange){
        .peer = returning ? temporary->peer : target->peer,
        .epoch = returning ? temporary->peer_epoch : target->epoch,
        .publication = returning ? 0 : target->entry.publication,
        .owner_id = returning ? temporary->originals[0] : target->entry.ids[0],
        .waiting_in = current, .waiting_id = truck_id(current), .until = now + 18000};
    finish_seat_change(now);
    return 1;
}

/* Stock 'recall' is distinct from changing cabs. Moving a parked mirror
 * before the owner acknowledges it would create an unrelated local truck. */
__declspec(dllexport) unsigned FleetRecall(void *truck) {
    if (!session.driver || !session.world || session.world != game_world() ||
        GLOBAL(void *,0xbb8228) != session.driver || !FIELD(void *,session.driver,0x10)) return 0;
    const Fleet *loan = find_truck(truck,false);
    if (find_truck(truck,true)) return 1;
    if (!mirror_for(truck) && (!loan || loan->phase != RETURNING)) return 0;
    if (!FleetSelectRemote(truck)) return 0;
    if (pending_seat.until) pending_seat.recall = true;
    return 1;
}

static void recall_confirmed(Fleet *loan) {
    /* Same XZ origin, forward vector, distance limits and switches as the
     * confirmed map command at 0x6f5959..0x6f5a0e. Keep the game's own
     * collision test, cargo rules and selection of the replacement cab. */
    Pose reference;
    if (!read_truck_pose(FIELD(void *,session.driver,0x10),reference)) return;
    void *cab = loan->proxy[TRACTOR];
    if (!winch_free(cab) || (loan->proxy[TRAILER] && !winch_free(loan->proxy[TRAILER]))) {
        show_notice(L"Перед вызовом машины отсоедините лебёдку",3000);
        return;
    }
    float position[2] = {reference[12], reference[14]};
    float forward[2] = {reference[0], reference[2]};
    typedef void *(*Recall)(void *,const float *,const float *,float,float,unsigned,unsigned,unsigned);
    void *next = PROC(Recall,0x6f6490)(cab,position,forward,8.0f,16.0f,1,1,0);
    if (!next) {
        show_notice(L"Недостаточно места для вызова машины",3000);
        return;
    }
    if (loan->proxy[TRACTOR] != next || !present_part(next,loan->aliases[TRACTOR])) return;
    select_truck(next);
    void **camera = PROC(void **(*)(void),0x1e150)();
    if (camera && *camera) FIELD(float,*camera,0x524) = 0.2f;
}

static void sync_parking(void *network, ULONGLONG now) {
    if (!OPTION(PARKING)) {
        while (mirror_count) discard_mirror(network,&mirrors[mirror_count-1]);
        pending_seat.until=0;
        return;
    }
    for (size_t i = 0; i < mirror_count; ++i) mirrors[i].seen = false;
    for (size_t k = 0; k < trusted_count; ++k) {
        const Catalog *c = &catalogs[k];
        for (unsigned i = 0; i < c->count; ++i) {
            const Listing *e = &c->entries[i];
            Parked *m = by_publication(c->member,e->publication);
            if (!m || m->epoch != c->epoch || !intact(m)) continue;
            m->seen = true;
            m->catalog_deadline = 0;
            if (e->revision > m->entry.revision && !claim_for(m->peer,e->publication) &&
                !tow_started(m) && !service_changed(m,now)) {
                /* A late part record is retried next poll. No new object or
                 * local ID is needed to show the owner's updated supplies. */
                RigState refreshed, live;
                if (!read_parked(c,e,&refreshed) ||
                    !capture_rig(m->parts[0],m->parts[1],&live)) continue;
                bool compatible = !memcmp(m->entry.ids,e->ids,sizeof e->ids);
                for (unsigned j=0; j<RIG_PARTS; ++j)
                    if (m->parts[j] && (!same_truck(&live.parts[j],&refreshed.parts[j]) ||
                        !same_mounts(&live.parts[j],&refreshed.parts[j]))) compatible = false;
                if (!compatible) { m->seen = false; continue; }
                bool moved = false;
                for (unsigned j=0; j<RIG_PARTS; ++j)
                    if (m->parts[j] && moved_on_stand(live.parts[j].pose,refreshed.parts[j].pose)) moved=true;
                for (unsigned j=0; j<RIG_PARTS; ++j) {
                    if (!m->parts[j]) continue;
                    if (moved) place_rig_part(m->parts[j],&refreshed.parts[j],false);
                    apply_resources(m->parts[j],&refreshed.parts[j]);
                }
                m->entry = *e;
                remember_levels(m);
            }
        }
    }
    for (size_t i = mirror_count; i > 0; --i) {
        Parked *m = &mirrors[i-1];
        Fleet *claim = claim_for(m->peer,m->entry.publication);
        /* Steam may miss the first read after a local attachment. Keep only
         * a live rope for four polls, without requesting a stale listing.
         * A valid withdrawal, epoch change or departure bypasses this wait. */
        if (!m->seen && !claim && intact(m) && includes(unreadable,unreadable_count,m->peer) &&
            (!winch_free(m->parts[TRACTOR]) || (m->parts[TRAILER] && !winch_free(m->parts[TRAILER])))) {
            if (!m->catalog_deadline) m->catalog_deadline = now + 400;
            if (now < m->catalog_deadline) continue;
        }
        if (!intact(m) || (!m->seen && (!claim || claim->phase != REQUESTING))) {
            discard_mirror(network,m);
            continue;
        }
        hide_duplicate(network,m);
        /* The native local winch has already chosen the exact two points and
         * length. Never replace that rope with an automatically chosen pair. */
        if (tow_started(m)) {
            m->towed = true;
            if (!claim) request_truck(m,WINCH,now);
        } else if (!claim && service_changed(m,now) && now - m->changed_at >= SERVICE_IDLE_MS) {
            /* Reuse the non-driving handoff. The usual READY and RETURN
             * complete it without seating the mechanic or creating a rope. */
            request_truck(m,WINCH,now);
        }
    }
    /* Bound work on the game's main thread. A cold join can span several
     * ticks. Loading never repeats for a publication already in the world. */
    unsigned attempts = 0;
    for (size_t k = 0; k < trusted_count; ++k) {
        const Catalog *c = &catalogs[k];
        Fleet *slot = transaction(c->member,TAKE_SEAT);
        Fleet *tow = transaction(c->member,TAKE_WINCH);
        if (!slot || !slot->greeted || slot->peer_epoch != c->epoch || slot->missing_since ||
            !tow || !tow->greeted || tow->peer_epoch != c->epoch || tow->missing_since) continue;
        for (unsigned i = 0; i < c->count; ++i) {
            const Listing *e = &c->entries[i];
            if (by_publication(c->member,e->publication) || original_pending(c->member,e->ids[0])) continue;
            LoadRetry *retry = &retries[0];
            for (size_t r = 0; r < MAX_PARKED; ++r) {
                if (retries[r].peer == c->member && retries[r].publication == e->publication) {
                    retry = &retries[r];
                    break;
                }
                if (retries[r].after < retry->after) retry = &retries[r];
            }
            bool repeated = retry->peer == c->member && retry->publication == e->publication;
            if (repeated && now < retry->after) continue;
            unsigned delay = load_mirror(network,c,e,repeated);
            if (!delay) {
                *retry = (LoadRetry){0};
                return;
            }
            /* A missing DLC or a delayed trailer must not starve other rigs. */
            *retry = (LoadRetry){c->member, e->publication, now + delay};
            if (++attempts == 4) return;
        }
    }
}
