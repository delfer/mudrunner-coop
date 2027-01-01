/* Shared trucks for the Windows x64 Steam build 9640861. Steam lobby member
 * data carries the handoff; the game keeps sending ordinary truck updates. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <bcrypt.h>
#include <wincrypt.h>
#include <math.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

enum { MAX_ADDONS = 16, MAX_WORLD_TRUCKS = 65535, INVALID_TRUCK = 65535 };
enum { NODE_NAME = 40, MAX_MOUNT_LINKS = 4, METADATA_BYTES = 8192 };
enum { MAX_PEERS = 3, MAX_MEMBERS = MAX_PEERS + 1 };
enum { TRACTOR = 0, TRAILER = 1, RIG_PARTS = 2 };
enum { JOINT_RETURN = 2 }; /* two independent loans now share a hitch */
enum { IDLE, REQUESTING, LENDING, BORROWED, RETURNING, ACKNOWLEDGING };
enum { HELLO = 1, REQUEST, OFFER, ACCEPTED, READY, RETURN, ACK, DECLINED, PARK };
enum { SEAT = 1, WINCH, TRAILER_FUEL };
/* Separate member-data keys in both directions. The two transactions can
 * swap roles when the local driver enters the truck on the end of the rope. */
enum { GIVE_SEAT, TAKE_SEAT, GIVE_WINCH, TAKE_WINCH, CHANNELS };
enum { MAX_LOANS = MAX_PEERS * CHANNELS, MAX_OBSERVED = MAX_PEERS * (MAX_PEERS - 1) * 2 };
enum { COLLECT_NORMALLY, COLLECT_SKIP, COLLECT_FULL };
enum { NET_PARKED = 0x310, NET_LOAN = 0x311, NET_HIDDEN = 0x312 };

typedef float Pose[16];
typedef uint64_t SteamId;
typedef struct { void **begin, **end, **capacity; } Vector;
typedef struct { union { char local[16]; char *heap; }; size_t size, capacity; } String;
typedef struct { const String *begin, *end, *capacity; } MountLinks;
typedef struct {
    char asset[64], parent[NODE_NAME], links[MAX_MOUNT_LINKS][NODE_NAME];
    Pose mount;
    float fuel;
    uint32_t repair, load_points;
    uint8_t link_count;
} Addon;
typedef struct {
    String asset, parent;
    MountLinks links;
    Pose mount;
    float fuel;
    uint32_t repair;
} NativeAddon;
typedef struct {
    String asset;
    const NativeAddon *begin, *end, *capacity;
    float fuel;
    uint32_t damage;
} NativeTruck;
typedef struct {
    char asset[64];
    Pose pose;
    float fuel, fuel_capacity;
    uint32_t damage, damage_capacity, repair, repair_capacity;
    uint8_t addon_count;
    Addon addons[MAX_ADDONS];
} TruckState;
typedef struct {
    float position[3];
    char node[NODE_NAME];
} HitchPoint;
typedef struct { HitchPoint tractor, trailer; } Hitch;
typedef struct {
    float position[3];
    float pad;
    String node;
} NativeHitchPoint;
typedef struct { NativeHitchPoint tractor, trailer; } NativeHitch;
typedef struct {
    TruckState parts[RIG_PARTS];
    Hitch hitch;
    bool coupled;
} RigState;
typedef struct {
    SteamId from, to;
    uint64_t sender, receiver, ticket, publication, epoch;
    uint32_t version, channel, revision, missing_parts;
    uint16_t originals[RIG_PARTS], aliases[RIG_PARTS];
    uint8_t message, intent, part, coupled;
    Hitch hitch;
    TruckState truck;
} Message;
_Static_assert(offsetof(NativeTruck, damage) == 0x3c, "Truck descriptor layout");
_Static_assert(sizeof(NativeAddon) == 0xa0 && offsetof(NativeAddon, mount) == 0x58, "Addon descriptor layout");
_Static_assert(sizeof(NativeHitch) == 0x60 && offsetof(NativeHitchPoint, node) == 0x10, "Trailer hitch layout");
_Static_assert(4 * ((sizeof(Message) + 2) / 3) + 1 <= METADATA_BYTES, "Steam lobby metadata limit");
typedef void (*GameFree)(void *);
typedef void *(*GameMatrixMultiply)(float *, const void *, const void *);
typedef void **(*GameSteamContext)(void *);
typedef struct {
    void *model, *scene;
} Model;
typedef struct {
    SteamId peer;
    uint16_t id;
    void *model, *scene;
} HiddenTruck;
typedef struct {
    void *matchmaking;
    SteamId lobby, self;
    int (*number)(void *, SteamId);
    SteamId (*member)(void *, SteamId, int);
    SteamId (*own_id)(void *);
    const char *(*get)(void *, SteamId, SteamId, const char *);
    void (*set)(void *, SteamId, const char *, const char *);
} Steam;

typedef struct {
    void *model;
    float fuel;
    uint32_t repair;
} Supplies;
typedef struct {
    uint32_t damage;
    Supplies stores[MAX_ADDONS+1];
} PartLevels;
typedef struct { PartLevels parts[RIG_PARTS]; } Levels;

typedef struct {
    SteamId peer;
    uint64_t nonce, peer_nonce, ticket, last_request, since, capture_since, missing_since;
    unsigned phase, intent, channel;
    bool confirmed, greeted, cached_remote, missing_state;
    ULONGLONG sample_at[RIG_PARTS];
    bool servicing, have_snapshot;
    bool was_towed;
    ULONGLONG released_at, last_motion;
    Pose release_pose[RIG_PARTS];
    ULONGLONG changed_at, ack_since, ready_at;
    unsigned ready_retries;
    Levels snapshot;
    uint32_t revision, missing_parts;
    uint64_t publication, peer_epoch;
    uint16_t originals[RIG_PARTS], aliases[RIG_PARTS], previous_id;
    void *owned[RIG_PARTS], *proxy[RIG_PARTS], *previous;
    HiddenTruck hidden[RIG_PARTS];
    Model parked[RIG_PARTS][MAX_ADDONS + 1];
    size_t model_count[RIG_PARTS];
    bool nearby[RIG_PARTS];
    RigState original, returned;
} Fleet;

typedef struct {
    SteamId borrower, owner;
    unsigned channel;
    uint64_t ticket;
    uint16_t aliases[RIG_PARTS];
    HiddenTruck parked[RIG_PARTS];
} ObservedLoan;

typedef struct {
    void *truck;
    uint16_t id;
    ULONGLONG until;
} RestoredPart;

typedef struct {
    Steam steam;
    void *world, *driver;
    Fleet loans[MAX_LOANS];
    ObservedLoan observed[MAX_OBSERVED];
    RestoredPart restored[2 * MAX_LOANS * RIG_PARTS];
    uint64_t epoch;
} Session;

static const char fleet_key[] = "mudrunner_fleet_9640861_14_";
enum { FLEET_KEY_BYTES = sizeof fleet_key + 18 };
static const uint32_t version = UINT32_C(0x464d000e);
static uintptr_t game;
static Session session;
static void *placing_truck;
static void *saved_trucks[MAX_WORLD_TRUCKS];
static ULONGLONG next_poll;


#define PROC(type, rva) ((type)(game + (rva)))
#define FIELD(type, ptr, offset) (*(type *)((uintptr_t)(ptr) + (offset)))
#define GLOBAL(type, rva) FIELD(type, game, rva)

static void *game_world(void) {
    void *owner = GLOBAL(void *, 0xbacf38);
    return owner ? FIELD(void *, owner, 0x18) : NULL;
}

static Vector *truck_list(void) {
    return (Vector *)(game + 0xbb9768);
}

static size_t vector_size(const void *begin, const void *end) {
    uintptr_t first = (uintptr_t)begin, last = (uintptr_t)end;
    if (last < first || (last - first) % sizeof(void *) || last - first > MAX_WORLD_TRUCKS * sizeof(void *))
        return 0;
    return (last - first) / sizeof(void *);
}

static bool present(const void *truck) {
    const Vector *list = truck_list();
    if (!truck || !vector_size(list->begin, list->end))
        return false;
    for (void **slot = list->begin; slot < list->end; ++slot)
        if (*slot == truck)
            return true;
    return false;
}

static bool owned_by_driver(const void *driver, const void *truck) {
    const void *head = FIELD(void *, driver, 0xc0);
    const void *node = head ? FIELD(void *, head, 8) : NULL;
    while (node && !FIELD(uint8_t, node, 0x19)) {
        uintptr_t key = FIELD(uintptr_t, node, 0x20);
        if (key == (uintptr_t)truck)
            return true;
        node = FIELD(void *, node, key < (uintptr_t)truck ? 0x10 : 0);
    }
    return false;
}

static bool valid_asset(const char asset[64]) {
    size_t n = strnlen(asset, 64);
    if (!n || n == 64)
        return false;
    for (size_t i = 0; i < n; ++i) {
        char ch = asset[i];
        if (!((ch >= 'a' && ch <= 'z') || (ch >= '0' && ch <= '9') || ch == '_' || ch == '-'))
            return false;
    }
    return true;
}

static bool copy_asset(char asset[64], const String *name) {
    if (!name->size || name->size >= 64 || name->size > name->capacity ||
        (name->capacity >= 16 && !name->heap))
        return false;
    memcpy(asset, name->capacity < 16 ? name->local : name->heap, name->size);
    asset[name->size] = 0;
    return valid_asset(asset);
}

static bool valid_node(const char node[NODE_NAME], bool optional) {
    size_t size = strnlen(node, NODE_NAME);
    if (size == NODE_NAME || (!size && !optional))
        return false;
    for (size_t i = 0; i < size; ++i)
        if ((unsigned char)node[i] < 32 || (unsigned char)node[i] > 126)
            return false;
    return true;
}

static bool copy_node(char target[NODE_NAME], const char *name) {
    if (!name)
        return false;
    size_t size = strnlen(name, NODE_NAME);
    if (size == NODE_NAME)
        return false;
    memcpy(target, name, size + 1);
    return true;
}

static String native_string(const char *text) {
    String name = {.capacity = 15};
    name.size = strlen(text);
    if (name.size < sizeof name.local)
        memcpy(name.local, text, name.size + 1);
    else {
        name.heap = (char *)text;
        name.capacity = name.size;
    }
    return name;
}

static bool valid_pose(const float *pose) {
    for (unsigned i = 0; i < 16; ++i)
        if (!isfinite(pose[i]) || fabsf(pose[i]) > 4096.0f)
            return false;
    if (pose[3] != 0 || pose[7] != 0 || pose[11] != 0 || pose[15] != 1)
        return false;
    for (unsigned i = 0; i < 12; i += 4) {
        float length = pose[i] * pose[i] + pose[i + 1] * pose[i + 1] + pose[i + 2] * pose[i + 2];
        if (fabsf(1.0f - length) > 0.01f)
            return false;
    }
    float determinant = (pose[1] * pose[6] - pose[2] * pose[5]) * pose[8]
        + (pose[2] * pose[4] - pose[0] * pose[6]) * pose[9]
        + (pose[0] * pose[5] - pose[1] * pose[4]) * pose[10];
    return determinant > 0.99f;
}

static bool valid_mounts(const TruckState *state) {
    if (state->addon_count > MAX_ADDONS) return false;
    for (unsigned i = 0; i < state->addon_count; ++i) {
        const Addon *addon = &state->addons[i];
        if (!valid_asset(addon->asset) || !valid_node(addon->parent, true) ||
            !valid_pose(addon->mount) || !isfinite(addon->fuel) || addon->fuel < 0 ||
            addon->link_count > MAX_MOUNT_LINKS || addon->load_points > UINT16_MAX)
            return false;
        for (unsigned link = 0; link < addon->link_count; ++link)
            if (!valid_node(addon->links[link], false))
                return false;
    }
    return true;
}

static bool valid_state(const TruckState *state) {
    return valid_asset(state->asset) && valid_pose(state->pose) &&
        isfinite(state->fuel) && isfinite(state->fuel_capacity) &&
        state->fuel >= 0 && state->fuel_capacity >= state->fuel &&
        state->damage <= state->damage_capacity && state->repair <= state->repair_capacity &&
        valid_mounts(state);
}

static bool winch_free(const void *truck) {
    return truck && !FIELD(void *, truck, 0x6b8) && !FIELD(void *, truck, 0x6d8);
}

static bool capture_addon(const void *model, Addon *addon) {
    if (!model || !copy_asset(addon->asset, (const String *)((uintptr_t)model + 0x3a8)))
        return false;
    const void *attachment = FIELD(void *, model, 8);
    const void *frame = attachment ? FIELD(void *, attachment, 0) : NULL;
    const char *parent = frame ? FIELD(const char *, frame, 0) : NULL;
    if (!copy_node(addon->parent, parent ? parent : ""))
        return false;
    memcpy(addon->mount, (const char *)model + 0x2d8, sizeof addon->mount);
    addon->fuel = FIELD(float, model, 0x3e8);
    addon->repair = FIELD(uint32_t, model, 0x3f0);
    addon->load_points = PROC(uint32_t (*)(const char *, bool), 0x7ca680)(addon->asset, true);
    MountLinks links = FIELD(MountLinks, model, 0x318);
    uintptr_t bytes = (uintptr_t)links.end - (uintptr_t)links.begin;
    if (bytes % sizeof(String) || bytes > MAX_MOUNT_LINKS * sizeof(String))
        return false;
    addon->link_count = (uint8_t)(bytes / sizeof(String));
    for (unsigned i = 0; i < addon->link_count; ++i) {
        const String *link = &links.begin[i];
        if (link->size >= NODE_NAME || link->size > link->capacity ||
            !copy_node(addon->links[i], link->capacity < 16 ? link->local : link->heap))
            return false;
    }
    return true;
}

/* 0x730348 (save) and 0x794488 (Steam) both calculate the world transform
 * from the truck pivot and its root frame. A Havok body matrix has a
 * different basis and may also have an offset from that pivot. */
static bool read_truck_pose(const void *truck, float *out) {
    const void *model = truck ? FIELD(void *, truck, 0x10) : NULL;
    const void *asset = model ? FIELD(void *, model, 0x60) : NULL;
    const void *root = asset ? FIELD(void *, asset, 0x50) : NULL;
    if (!root || !FIELD(void *, model, 0x1a0))
        return false;
    const char *bones = FIELD(const char *, model, 0x68);
    const char *end = FIELD(const char *, model, 0x70);
    size_t index = FIELD(uint16_t, root, 0x60);
    if (!bones || end <= bones || (size_t)(end - bones) / 0xe0 <= index)
        return false;
    _Alignas(16) Pose world;
    GLOBAL(GameMatrixMultiply, 0x995458)(world, (const char *)truck + 0x180, bones + index * 0xe0 + 0x50);
    world[3] = world[7] = world[11] = 0;
    world[15] = 1;
    if (!valid_pose(world))
        return false;
    memcpy(out, world, sizeof world);
    return true;
}

static bool capture_chassis(void *truck, TruckState *out) {
    memset(out, 0, sizeof *out);
    if (!read_truck_pose(truck, out->pose))
        return false;
    void *model = FIELD(void *, truck, 0x10);
    if (!copy_asset(out->asset, (const String *)((uintptr_t)model + 0x3a8)))
        return false;
    out->fuel = FIELD(float, model, 0x3e8);
    out->fuel_capacity = FIELD(float, model, 0x3ec);
    out->damage = FIELD(uint32_t, truck, 0xc8);
    out->damage_capacity = FIELD(uint32_t, truck, 0xcc);
    out->repair = FIELD(uint32_t, model, 0x3f0);
    out->repair_capacity = FIELD(uint32_t, model, 0x3f4);
    return valid_state(out);
}

static bool capture_mounts(void *truck, TruckState *out) {
    void **first = FIELD(void **, truck, 0x150);
    void **last = FIELD(void **, truck, 0x158);
    size_t count = vector_size(first, last);
    if ((first != last && !count) || count > MAX_ADDONS)
        return false;
    out->addon_count = (uint8_t)count;
    for (size_t i = 0; i < count; ++i)
        if (!capture_addon(first[i], &out->addons[i]))
            return false;
    return valid_mounts(out);
}

static bool capture(void *truck, TruckState *out) {
    return capture_chassis(truck,out) && capture_mounts(truck,out);
}

static bool same_truck(const TruckState *first, const TruckState *second) {
    return !strcmp(first->asset, second->asset) && first->fuel_capacity == second->fuel_capacity &&
        first->damage_capacity == second->damage_capacity && first->repair_capacity == second->repair_capacity;
}

static bool same_mounts(const TruckState *first, const TruckState *second) {
    if (first->addon_count != second->addon_count)
        return false;
    for (unsigned i = 0; i < first->addon_count; ++i) {
        const Addon *a = &first->addons[i], *b = &second->addons[i];
        if (strcmp(a->asset, b->asset) || strcmp(a->parent, b->parent) ||
            a->load_points != b->load_points || a->link_count != b->link_count)
            return false;
        /* Asset loading can normalize a rotation or the sign of zero. */
        for (unsigned k = 0; k < 16; ++k)
            if (fabsf(a->mount[k] - b->mount[k]) > 0.0001f) return false;
        for (unsigned link = 0; link < a->link_count; ++link)
            if (strcmp(a->links[link], b->links[link]))
                return false;
    }
    return true;
}

static uint16_t truck_id(const void *truck) {
    void *model = truck ? FIELD(void *, truck, 0x10) : NULL;
    return model ? FIELD(uint16_t, model, 0x50) : INVALID_TRUCK;
}

static bool valid_hitch_point(const HitchPoint *point) {
    if (!valid_node(point->node, true))
        return false;
    for (unsigned i = 0; i < 3; ++i)
        if (!isfinite(point->position[i]) || fabsf(point->position[i]) > 128.0f)
            return false;
    return true;
}

static bool capture_hitch_point(const NativeHitchPoint *native, HitchPoint *point) {
    const String *name = &native->node;
    if (name->size >= NODE_NAME || name->size > name->capacity ||
        !copy_node(point->node, name->capacity < 16 ? name->local : name->heap))
        return false;
    memcpy(point->position, native->position, sizeof point->position);
    return valid_hitch_point(point);
}

static bool capture_connection(void *truck, void *trailer, RigState *state) {
    state->coupled = FIELD(void *, truck, 0x620) == trailer && FIELD(void *, trailer, 0x618) == truck;
    const NativeHitch *hitch = (const NativeHitch *)((const char *)truck + 0x5b8);
    return !state->coupled || (capture_hitch_point(&hitch->tractor, &state->hitch.tractor) &&
        capture_hitch_point(&hitch->trailer, &state->hitch.trailer));
}

static bool capture_rig(void *truck, void *trailer, RigState *state) {
    memset(state, 0, sizeof *state);
    if (!capture(truck, &state->parts[TRACTOR]))
        return false;
    if (!trailer)
        return true;
    if (!present(trailer) || !capture(trailer, &state->parts[TRAILER]))
        return false;
    return capture_connection(truck,trailer,state);
}

static NativeHitchPoint native_hitch_point(const HitchPoint *point) {
    NativeHitchPoint native = {.node = native_string(point->node)};
    memcpy(native.position, point->position, sizeof native.position);
    return native;
}

static NativeHitch native_hitch(const Hitch *hitch) {
    return (NativeHitch){native_hitch_point(&hitch->tractor), native_hitch_point(&hitch->trailer)};
}

static void detach_trailer(void *truck) {
    PROC(void (*)(void *), 0x8a6f60)(truck);
}

static bool connect_trailer(void *truck, void *trailer, const Hitch *points) {
    if (!truck || !trailer || FIELD(void *, truck, 0x620) || FIELD(void *, trailer, 0x618))
        return false;
    NativeHitch hitch = native_hitch(points);
    PROC(void (*)(void *, void *, const NativeHitch *, bool), 0x8a4a30)(truck, trailer, &hitch, true);
    return FIELD(void *, truck, 0x620) == trailer && FIELD(void *, trailer, 0x618) == truck;
}

static void set_resources(void *model, float fuel, uint32_t repair) {
    float capacity = FIELD(float, model, 0x3ec);
    uint32_t repair_max = FIELD(uint32_t, model, 0x3f4);
    if (fuel > capacity) fuel = capacity;
    if (repair > repair_max) repair = repair_max;
    PROC(void (*)(void *, float), 0x8cbde0)(model, fuel);
    PROC(void (*)(void *, uint32_t), 0x8cbed0)(model, repair);
}

/* 0x72cf1a uses (truck, saved_matrix, NULL, 1) to load a vehicle.
 * 0x6e08af uses the same routine with flag 0 to reposition one in place.
 * This updates chassis, attachments, every wheel and cached frame transforms.
 * A null terrain argument preserves the exact height even on a bridge. */
static void place_rig_part(void *truck, const TruckState *state, bool newly_loaded) {
    _Alignas(16) Pose target;
    memcpy(target, state->pose, sizeof target);
    PROC(void (*)(void *, const float *, void *, unsigned), 0x8a3d00)(truck, target, NULL, newly_loaded);
}

static void apply_resources(void *truck, const TruckState *state) {
    void *model = FIELD(void *, truck, 0x10);
    set_resources(model, state->fuel, state->repair);
    uint32_t limit = FIELD(uint32_t,truck,0xcc);
    if (limit) {
        FIELD(uint32_t, truck, 0xc8) = state->damage < limit ? state->damage : limit;
        PROC(void (*)(void *), 0x8a48c0)(truck);
    }
    Vector *addons = (Vector *)((char *)truck + 0x150);
    size_t count = vector_size(addons->begin, addons->end);
    bool applied[MAX_ADDONS] = {0};
    for (size_t i = 0; i < count; ++i) {
        void *addon = addons->begin[i];
        char asset[64];
        if (!addon)
            continue;
        if (!copy_asset(asset, (const String *)((uintptr_t)addon + 0x3a8)))
            continue;
        for (unsigned j = 0; j < state->addon_count; ++j) {
            if (!applied[j] && !strcmp(asset, state->addons[j].asset)) {
                set_resources(addon, state->addons[j].fuel, state->addons[j].repair);
                applied[j] = true;
                break;
            }
        }
    }
}

static void select_truck(void *truck) {
    PROC(void (*)(void *, void *, void *, unsigned), 0x6b9e80)(session.driver, session.world, truck, 0);
}

static void delete_truck(void *truck) {
    PROC(void (*)(void *, unsigned), 0x1a8200)(truck, 1);
}

static MountLinks native_links(const Addon *addon, String *links) {
    for (unsigned i = 0; i < addon->link_count; ++i)
        links[i] = native_string(addon->links[i]);
    return (MountLinks){links, links + addon->link_count, links + addon->link_count};
}

static void *load_truck(const TruckState *state) {
    NativeAddon items[MAX_ADDONS];
    String links[MAX_ADDONS][MAX_MOUNT_LINKS];
    for (unsigned i = 0; i < state->addon_count; ++i) {
        const Addon *from = &state->addons[i];
        NativeAddon *to = &items[i];
        to->asset = native_string(from->asset);
        to->parent = native_string(from->parent);
        to->links = native_links(from, links[i]);
        memcpy(to->mount, from->mount, sizeof to->mount);
        to->fuel = from->fuel;
        to->repair = from->repair;
    }
    NativeTruck descriptor = {native_string(state->asset), items, items + state->addon_count,
        items + state->addon_count, state->fuel, state->damage};
    return PROC(void *(*)(const NativeTruck *, unsigned), 0x89fd10)(&descriptor, 1);
}

static bool replace_addons(void *truck, const TruckState *state) {
    Vector *addons = (Vector *)((char *)truck + 0x150);
    size_t count = vector_size(addons->begin, addons->end);
    if (count > MAX_ADDONS)
        return false;
    while (count)
        PROC(void (*)(void *, unsigned), 0x8a7370)(truck, (unsigned)--count);
    for (unsigned i = 0; i < state->addon_count; ++i) {
        const Addon *addon = &state->addons[i];
        String parents[MAX_MOUNT_LINKS];
        MountLinks links = native_links(addon, parents);
        _Alignas(16) Pose mount;
        memcpy(mount, addon->mount, sizeof mount);
        void *model = PROC(void *(*)(void *, const char *, const float *, const char *, const MountLinks *), 0x89c0d0)
            (truck, addon->asset, mount, addon->parent[0] ? addon->parent : NULL, &links);
        if (!model)
            return false;
        set_resources(model, addon->fuel, addon->repair);
    }
    TruckState mounted = {0};
    return capture_mounts(truck,&mounted) && same_mounts(state,&mounted);
}

static bool can_mount_configuration(const TruckState *state) {
    void *candidate = load_truck(state);
    if (!candidate)
        return false;
    /* A factory preview has no final placement yet. Compare the actual
     * attachment list directly as the game's save loader does at 0x72ced8. */
    TruckState prepared = {0};
    const char *model = FIELD(const char *,candidate,0x10);
    bool ok = model && copy_asset(prepared.asset,(const String *)(model+0x3a8)) &&
        !strcmp(state->asset,prepared.asset) && capture_mounts(candidate, &prepared) &&
        same_mounts(state, &prepared);
    delete_truck(candidate);
    return ok;
}

static void *create_truck(const TruckState *state) {
    void *truck = load_truck(state);
    if (!truck)
        return NULL;
    Pose initial;
    const Vector *mounted = (const Vector *)((const char *)truck+0x150);
    if (vector_size(mounted->begin,mounted->end) != state->addon_count || !read_truck_pose(truck, initial)) {
        delete_truck(truck);
        return NULL;
    }
    placing_truck = truck;
    __try {
        place_rig_part(truck, state, true);
    } __finally {
        placing_truck = NULL;
    }

    TruckState local;
    if (!present(truck) || truck_id(truck) == INVALID_TRUCK || !capture(truck, &local) ||
        !same_truck(state, &local) || !same_mounts(state, &local)) {
        delete_truck(truck);
        return NULL;
    }
    apply_resources(truck, state);
    return truck;
}

static void change_scene(void *model, void *scene, unsigned slot) {
    if (scene) {
        void **vtable = FIELD(void **, model, 0);
        ((void (*)(void *, void *))vtable[slot])(model, scene);
    }
}

static bool model_in_world(const void *model) {
    const void *root = model ? FIELD(void *, model, 0x1a0) : NULL;
    return root && FIELD(void *, root, 0x10);
}

static bool stash_owner(Fleet *loan, unsigned part, void *truck, size_t addons) {
    const Vector *attached = (const Vector *)((const char *)truck + 0x150);
    if (addons > MAX_ADDONS || vector_size(attached->begin, attached->end) != addons)
        return false;
    /* A free parked truck can have one simulation reference from the
     * proximity pass. Do not take away somebody else's active reference. */
    bool nearby = (FIELD(uint32_t, truck, 0x5b0) & 0x100u) != 0;
    if (FIELD(uint32_t, truck, 0x20) != (unsigned)nearby)
        return false;
    Model *saved = loan->parked[part];
    for (size_t i = 0; i <= addons; ++i) {
        void *model = i ? attached->begin[i - 1] : FIELD(void *, truck, 0x10);
        if (!model)
            return false;
        saved[i] = (Model){model, FIELD(void *, model, 0x58)};
    }
    loan->model_count[part] = addons + 1;
    /* The world tick toggles near vehicles with 0x67230, which balances
     * the simulation reference and removes the entire rig via 0x8960f0.
     * Sleeping trucks may instead have a separate set of static bodies.
     * Remove those too until the game evaluates the returned position. */
    loan->nearby[part] = nearby;
    if (nearby)
        PROC(void (*)(void *, bool), 0x67230)(truck, false);
    if (FIELD(void *, truck, 0x658) != FIELD(void *, truck, 0x660))
        PROC(void (*)(void *, bool), 0x89f6f0)(truck, false);
    for (size_t i = addons + 1; i > 0; --i) {
        void *model = saved[i - 1].model;
        if (model_in_world(model))
            return false;
        change_scene(model, FIELD(void *, model, 0x58), 4);
    }
    return true;
}

static void wake_owner(const Fleet *loan, unsigned part, void *truck) {
    size_t count = loan->model_count[part];
    if (!count) return;
    const Model *saved = loan->parked[part];
    const Vector *attached = (const Vector *)((const char *)truck + 0x150);
    size_t addons = vector_size(attached->begin, attached->end);
    void *main_model = FIELD(void *, truck, 0x10);
    for (size_t i = 0; i <= addons; ++i) {
        void *model = i ? attached->begin[i - 1] : main_model;
        if (!model || FIELD(void *, model, 0x58)) continue;
        for (size_t j = 0; j < count; ++j) {
            if (model == saved[j].model) {
                change_scene(model, saved[j].scene, 3);
                break;
            }
        }
    }
    if (main_model == saved[0].model && loan->nearby[part])
        PROC(void (*)(void *, bool), 0x67230)(truck, true);
}

static bool includes(const SteamId *ids, size_t count, SteamId id) {
    for (size_t i = 0; i < count; ++i)
        if (ids[i] == id)
            return true;
    return false;
}

static size_t lobby_members(const Steam *steam, SteamId members[MAX_MEMBERS]);
static bool parking_participant(SteamId peer);
#include "CoopControls.h"

static bool open_steam(Steam *steam, SteamId lobby) {
    HMODULE api = GetModuleHandleW(L"steam_api64.dll");
    if (!api)
        return false;
    void **ctx = GLOBAL(GameSteamContext, 0x9955b0)((void *)(game + 0xb7a980));
    if (!ctx || !ctx[1] || !ctx[4])
        return false;
    steam->matchmaking = ctx[4];
    steam->lobby = lobby;
    steam->own_id = (void *)GetProcAddress(api, "SteamAPI_ISteamUser_GetSteamID");
    steam->number = (void *)GetProcAddress(api, "SteamAPI_ISteamMatchmaking_GetNumLobbyMembers");
    steam->member = (void *)GetProcAddress(api, "SteamAPI_ISteamMatchmaking_GetLobbyMemberByIndex");
    steam->get = (void *)GetProcAddress(api, "SteamAPI_ISteamMatchmaking_GetLobbyMemberData");
    steam->set = (void *)GetProcAddress(api, "SteamAPI_ISteamMatchmaking_SetLobbyMemberData");
    if (!steam->own_id || !steam->number || !steam->member || !steam->get || !steam->set)
        return false;
    steam->self = steam->own_id(ctx[1]);
    return steam->self != 0;
}

static size_t lobby_members(const Steam *steam, SteamId members[MAX_MEMBERS]) {
    int count = steam->number(steam->matchmaking, steam->lobby);
    if (count < 1 || count > MAX_MEMBERS)
        return 0;
    for (int i = 0; i < count; ++i) {
        members[i] = steam->member(steam->matchmaking, steam->lobby, i);
        if (!members[i] || includes(members, (size_t)i, members[i]))
            return 0;
    }
    return includes(members, (size_t)count, steam->self) ? (size_t)count : 0;
}

static uint64_t random_ticket(void) {
    uint64_t value = 0;
    if (BCryptGenRandom(NULL, (PUCHAR)&value, sizeof value, BCRYPT_USE_SYSTEM_PREFERRED_RNG) < 0)
        return 0;
    return value;
}

static void member_key(char key[FLEET_KEY_BYTES], SteamId peer, unsigned part, unsigned channel) {
    static const char digits[] = "0123456789abcdef";
    memcpy(key, fleet_key, sizeof fleet_key - 1);
    for (unsigned i = 0; i < 16; ++i)
        key[sizeof fleet_key + 14 - i] = digits[(peer >> (i * 4)) & 15];
    key[sizeof fleet_key + 15] = part == TRAILER ? 't' : 'v';
    key[sizeof fleet_key + 16] = (char)('0' + channel);
    key[sizeof fleet_key + 17] = 0;
}

static void send_part(const Message *packet, const TruckState *truck) {
    const Steam *steam = &session.steam;
    DWORD bytes = truck ? offsetof(Message, truck.addons) + truck->addon_count * sizeof(Addon) : offsetof(Message, truck);
    char encoded[METADATA_BYTES];
    DWORD length = sizeof encoded;
    if (CryptBinaryToStringA((const BYTE *)packet, bytes, CRYPT_STRING_BASE64 | CRYPT_STRING_NOCRLF, encoded, &length)) {
        char key[FLEET_KEY_BYTES];
        member_key(key, packet->to, packet->part, packet->channel);
        steam->set(steam->matchmaking, steam->lobby, key, encoded);
    }
}

static void publish(const Fleet *loan, unsigned message, const RigState *rig) {
    Message packet;
    memset(&packet, 0, sizeof packet);
    packet.version = version;
    packet.epoch = session.epoch;
    packet.channel = loan->channel;
    packet.revision = loan->revision;
    if (message == RETURN) packet.missing_parts = loan->missing_parts;
    packet.publication = loan->publication;
    packet.from = session.steam.self;
    packet.to = loan->peer;
    packet.sender = loan->nonce;
    packet.receiver = loan->peer_nonce;
    packet.ticket = loan->ticket;
    packet.message = (uint8_t)message;
    packet.intent = (uint8_t)loan->intent;
    memcpy(packet.originals, loan->originals, sizeof packet.originals);
    memcpy(packet.aliases, loan->aliases, sizeof packet.aliases);
    if (rig) {
        packet.coupled = message == RETURN && rig->coupled && loan->originals[TRAILER] == INVALID_TRUCK
            ? JOINT_RETURN : rig->coupled;
        packet.hitch = rig->hitch;
        if (loan->originals[TRAILER] != INVALID_TRUCK) {
            packet.truck = rig->parts[TRAILER];
            packet.part = TRAILER;
            send_part(&packet, &packet.truck);
        }
        packet.truck = rig->parts[TRACTOR];
    }
    packet.part = TRACTOR;
    send_part(&packet, rig ? &packet.truck : NULL);
}

static bool receive_part(SteamId from, SteamId to, unsigned part, unsigned channel, Message *packet) {
    const Steam *steam = &session.steam;
    char key[FLEET_KEY_BYTES];
    member_key(key, to, part, channel);
    const char *encoded = steam->get(steam->matchmaking, steam->lobby, from, key);
    if (!encoded)
        return false;
    size_t length = strnlen(encoded, METADATA_BYTES);
    if (!length || length == METADATA_BYTES || length % 4)
        return false;
    memset(packet, 0, sizeof *packet);
    DWORD bytes = sizeof *packet;
    if (!CryptStringToBinaryA(encoded, (DWORD)length, CRYPT_STRING_BASE64 | CRYPT_STRING_STRICT,
                              (BYTE *)packet, &bytes, NULL, NULL) ||
        bytes < offsetof(Message, truck) || packet->version != version ||
        packet->from != from || packet->to != to || packet->part != part || !packet->sender || !packet->epoch ||
        packet->channel != channel || (packet->intent < SEAT || packet->intent > TRAILER_FUEL) ||
        packet->message < HELLO || packet->message > PARK ||
        (packet->missing_parts && (packet->message != RETURN || packet->coupled ||
            packet->originals[TRAILER] == INVALID_TRUCK || packet->missing_parts > 2)))
        return false;
    if (packet->message == OFFER || packet->message == RETURN || packet->message == PARK)
        return packet->truck.addon_count <= MAX_ADDONS &&
            bytes == offsetof(Message, truck.addons) + packet->truck.addon_count * sizeof(Addon);
    return part == TRACTOR && bytes == offsetof(Message, truck);
}

static bool receive(SteamId from, SteamId to, unsigned channel, Message *packet) {
    return receive_part(from, to, TRACTOR, channel, packet) && packet->message != PARK;
}

static bool receive_rig(const Message *packet, RigState *rig) {
    if (!valid_state(&packet->truck) || packet->coupled > 1)
        return false;
    memset(rig, 0, sizeof *rig);
    rig->parts[TRACTOR] = packet->truck;
    if (packet->originals[TRAILER] == INVALID_TRUCK)
        return !packet->coupled;
    Message trailer;
    if (packet->originals[TRACTOR] == packet->originals[TRAILER] ||
        !receive_part(packet->from, packet->to, TRAILER, packet->channel, &trailer) ||
        trailer.message != packet->message || trailer.intent != packet->intent || trailer.ticket != packet->ticket ||
        trailer.epoch != packet->epoch || trailer.publication != packet->publication ||
        trailer.revision != packet->revision || trailer.coupled != packet->coupled ||
        trailer.missing_parts != packet->missing_parts ||
        memcmp(&trailer.hitch, &packet->hitch, sizeof trailer.hitch) ||
        trailer.sender != packet->sender || trailer.receiver != packet->receiver ||
        memcmp(trailer.originals, packet->originals, sizeof trailer.originals) ||
        memcmp(trailer.aliases, packet->aliases, sizeof trailer.aliases) || !valid_state(&trailer.truck))
        return false;
    rig->parts[TRAILER] = trailer.truck;
    rig->coupled = (bool)packet->coupled;
    if (rig->coupled) {
        if (!valid_hitch_point(&packet->hitch.tractor) || !valid_hitch_point(&packet->hitch.trailer))
            return false;
        rig->hitch = packet->hitch;
    }
    return true;
}

static bool matches(const Fleet *loan, const Message *packet) {
    return packet->epoch == loan->peer_epoch && packet->publication == loan->publication &&
        packet->receiver == loan->nonce && packet->sender == loan->peer_nonce &&
        packet->ticket == loan->ticket && packet->intent == loan->intent &&
        (packet->originals[TRACTOR] == loan->originals[TRACTOR] ||
         (loan->phase == REQUESTING && loan->originals[TRACTOR] == INVALID_TRUCK) ||
         packet->message == DECLINED);
}

static Vector *remote_trucks(void *network, SteamId peer) {
    if (!network || !peer)
        return NULL;
    void *host = FIELD(void *, network, 0);
    void *client = FIELD(void *, network, 8);
    for (unsigned i = 0; i < 3; ++i) {
        SteamId id = 0;
        PROC(void *(*)(void *, SteamId *, unsigned), 0x797dd0)(network, &id, i);
        if (id == peer) {
            if (host)
                return (Vector *)((char *)host + 0x2c0 + 0xa0 * i);
            if (client)
                return (Vector *)((char *)client + 0x20 + 0xa0 * i);
        }
    }
    return NULL;
}

static void **remote_slot(Vector *trucks, uint16_t id) {
    if (!trucks || !vector_size(trucks->begin, trucks->end) || id == INVALID_TRUCK)
        return NULL;
    for (void **slot = trucks->begin; slot != trucks->end; ++slot) {
        void *record = *slot;
        if (record && FIELD(uint16_t, record, 0) == id)
            return slot;
    }
    return NULL;
}

static void erase_remote(void *network, SteamId peer, uint16_t id) {
    Vector *trucks = remote_trucks(network, peer);
    void **slot = remote_slot(trucks, id);
    if (!slot)
        return;
    void *record = *slot;
    PROC(void (*)(void *), 0x786370)(record);
    GLOBAL(GameFree, 0x994a08)(record);
    *slot = *--trucks->end;
}

static void mark_remote_loan(void *network, SteamId peer, uint16_t id) {
    void **slot = remote_slot(remote_trucks(network, peer), id);
    if (slot)
        FIELD(uint8_t, *slot, NET_LOAN) = 1;
}

/* Stock Steam message 0x27 decodes into the interpolation track at +0x38.
 * The destination quaternion and translation describe the accepted packet.
 * The render matrix at +0x94 may still be between the two last packets.
 * Keep values only, never a pointer into a peer's disposable roster. */
typedef struct {
    Pose pose;
    float fuel;
    uint32_t damage;
    ULONGLONG received;
} NetworkSample;

static bool read_network_sample(Vector *records, const Fleet *loan, unsigned part, NetworkSample *out) {
    void **slot = remote_slot(records, loan->aliases[part]);
    const char *record = slot ? *slot : NULL;
    const TruckState *expected = &loan->original.parts[part];
    if (!record || !FIELD(uint8_t,record,NET_LOAN) || !FIELD(uint8_t,record,0x275) ||
        FIELD(uint32_t,record,0x278) != UINT32_C(0x3146524d))
        return false;
    out->received = FIELD(ULONGLONG,record,0x280);
    char name[64];
    if (!out->received || out->received < loan->since ||
        !copy_asset(name, (const String *)(record + 8)) || strcmp(name,expected->asset))
        return false;
    _Alignas(16) float rotation[4];
    memcpy(rotation,record + 0x60,sizeof rotation);
    float norm = 0;
    for (unsigned i = 0; i < 4; ++i) norm += rotation[i] * rotation[i];
    if (!isfinite(norm) || fabsf(norm - 1.0f) > 0.001f) return false;
    _Alignas(16) Pose pose;
    typedef void *(*MatrixFromQuaternion)(float *,const float *);
    if (!GLOBAL(MatrixFromQuaternion,0x9952f0)(pose,rotation)) return false;
    memcpy(pose+12,record+0x88,3*sizeof(float));
    if (!valid_pose(pose)) return false;
    memcpy(out->pose,pose,sizeof pose);
    /* The high-detail record writes these two values at 0x785849. */
    out->fuel = FIELD(float,record,0x28);
    out->damage = FIELD(uint32_t,record,0x2c);
    return true;
}

static float rig_span(const RigState *rig) {
    float squared = 0;
    for (unsigned i = 12; i < 15; ++i) {
        float delta = rig->parts[TRACTOR].pose[i] - rig->parts[TRAILER].pose[i];
        squared += delta * delta;
    }
    return sqrtf(squared);
}

static void cache_native_state(Fleet *loan, void *network) {
    if (loan->phase != LENDING || !loan->confirmed) return;
    Vector *records = remote_trucks(network,loan->peer);
    unsigned count = loan->originals[TRAILER] == INVALID_TRUCK ? 1 : RIG_PARTS;
    /* A detached trailer can disappear from the active roster before the
     * cab. Keep each last valid transform independent of the other record. */
    bool updated = false;
    for (unsigned j = 0; j < count; ++j) {
        NetworkSample sample;
        if (!read_network_sample(records,loan,j,&sample) ||
            sample.received < loan->sample_at[j]) continue;
        if (!loan->cached_remote) {
            loan->returned = loan->original;
            loan->cached_remote = true;
        }
        TruckState *dst = &loan->returned.parts[j];
        memcpy(dst->pose,sample.pose,sizeof dst->pose);
        /* Resource limits belong to the parked configuration. A value
         * outside its limits must not discard a valid position or damage. */
        if (isfinite(sample.fuel) && sample.fuel >= 0 && sample.fuel <= dst->fuel_capacity)
            dst->fuel = sample.fuel;
        if (sample.damage <= dst->damage_capacity)
            dst->damage = sample.damage;
        loan->sample_at[j] = sample.received;
        updated = true;
    }
    if (updated && count == RIG_PARTS) {
        /* Don't rebuild a physical joint across the map after an unreported
         * detachment. A normal RETURN always provides the exact hitch. */
        ULONGLONG cab = loan->sample_at[TRACTOR], trailer = loan->sample_at[TRAILER];
        loan->returned.coupled = loan->original.coupled && cab && trailer &&
            (cab > trailer ? cab-trailer : trailer-cab) <= 2000 &&
            rig_span(&loan->returned) <= rig_span(&loan->original) + 1.5f;
    }
}

static const RigState *interrupted_state(const Fleet *loan) {
    return loan->phase == LENDING && loan->confirmed && loan->cached_remote &&
        session.world && session.world == game_world() ? &loan->returned : NULL;
}

static void hide_parked_model(void *network, HiddenTruck *hidden, SteamId peer, uint16_t id) {
    void **slot = remote_slot(remote_trucks(network, peer), id);
    void *model = slot ? FIELD(void *, *slot, 0x170) : NULL;
    void *scene = model ? FIELD(void *, model, 0x58) : NULL;
    if (model && !scene && FIELD(uint8_t, *slot, NET_HIDDEN))
        return;
    if (model) {
        *hidden = (HiddenTruck){peer, id, model, scene};
        FIELD(uint8_t, *slot, NET_HIDDEN) = 1;
        change_scene(model, scene, 4);
    }
}

static void show_parked_model(void *network, HiddenTruck *hidden) {
    if (hidden->model) {
        void **slot = remote_slot(remote_trucks(network, hidden->peer), hidden->id);
        if (slot) {
            FIELD(uint8_t, *slot, NET_HIDDEN) = 0;
            if (FIELD(void *, *slot, 0x170) == hidden->model && !FIELD(void *, hidden->model, 0x58))
                change_scene(hidden->model, hidden->scene, 3);
        }
    }
    *hidden = (HiddenTruck){0};
}

static const Fleet *find_truck(const void *truck, bool owned) {
    if (!truck || !session.world || session.world != game_world())
        return NULL;
    for (size_t i = 0; i < MAX_LOANS; ++i) {
        const Fleet *loan = &session.loans[i];
        const uint16_t *ids = owned ? loan->originals : loan->aliases;
        void *const *parts = owned ? loan->owned : loan->proxy;
        for (unsigned part = 0; part < RIG_PARTS; ++part)
            if (truck == parts[part] && truck_id(truck) == ids[part])
                return loan;
    }
    return NULL;
}

static bool present_part(const void *truck, uint16_t id) {
    return id != INVALID_TRUCK && present(truck) && truck_id(truck) == id;
}

/* Keep the refresh independently of the Steam member who just left. Once
 * clear_peer drops a disconnected peer's keys the remaining players must
 * still receive the final pose under the owner's original ID. */
static void announce_return(void *truck, uint16_t id) {
    RestoredPart *slot = &session.restored[0];
    for (size_t i = 0; i < sizeof session.restored / sizeof session.restored[0]; ++i) {
        RestoredPart *p = &session.restored[i];
        if (p->truck == truck && p->id == id) {
            slot = p;
            break;
        }
        if (p->until < slot->until) slot = p;
    }
    *slot = (RestoredPart){truck, id, GetTickCount64() + 4000};
}

/* A detached trailer occupies the primary slot in its own publication.
 * It remains a trailer in the world and must never be treated as a seat. */
static bool trailer_asset(const char *name) {
    for (unsigned i=0; trailer_names[i]; ++i)
        if (!strcmp(name,trailer_names[i])) return true;
    return false;
}

static bool standalone_trailer(const void *truck) {
    const char *model = truck ? FIELD(void *, truck, 0x10) : NULL;
    char name[64];
    return model && copy_asset(name,(const String *)(model+0x3a8)) && trailer_asset(name);
}

/* A winch or manual hitch can claim a detached cart in the primary slot.
 * The native hitch selector still walks that cart on its owner's machine.
 * Keep its model and simulation reference intact throughout the loan. */
static bool reserved_cart(const Fleet *loan) {
    return loan->intent == TRAILER_FUEL ||
        (loan->intent == WINCH && loan->originals[TRAILER] == INVALID_TRUCK &&
         trailer_asset(loan->original.parts[TRACTOR].asset));
}

static void restore_owner(Fleet *loan, const RigState *replacement) {
    if (loan->intent == TRAILER_FUEL) {
        void *cart = loan->owned[TRACTOR];
        if (replacement && present_part(cart,loan->originals[TRACTOR]) &&
            standalone_trailer(cart) && same_truck(&loan->original.parts[0],&replacement->parts[0])) {
            void *model = FIELD(void *,cart,0x10);
            float delta = replacement->parts[0].fuel - loan->original.parts[0].fuel;
            float value = FIELD(float,model,0x3e8) + delta;
            if (isfinite(value) && delta != 0)
                set_resources(model,fmaxf(0,value),FIELD(uint32_t,model,0x3f0));
        }
        loan->owned[TRACTOR] = NULL;
        return;
    }
    void *parts[RIG_PARTS] = {0};
    bool rejected_body = false;
    for (unsigned part = 0; part < RIG_PARTS; ++part) {
        void *truck = loan->owned[part];
        if (present_part(truck, loan->originals[part])) {
            parts[part] = truck;
            if (reserved_cart(loan)) {
                /* Never teleport a joint if a native action raced the return. */
                if (!standalone_trailer(truck) || !winch_free(truck) ||
                    FIELD(void *, truck, 0x618) || FIELD(void *, truck, 0x620))
                    replacement = NULL;
            } else {
                wake_owner(loan, part, truck);
            }
            if (replacement) {
                const TruckState *old = &loan->original.parts[part];
                const TruckState *next = &replacement->parts[part];
                if (!same_mounts(old, next)) {
                    if (!can_mount_configuration(next)) {
                        rejected_body = true;
                    } else if (!replace_addons(truck,next)) {
                        replace_addons(truck,old);
                        rejected_body = true;
                    }
                }
                place_rig_part(truck, next, false);
                apply_resources(truck, next);
            }
            announce_return(truck, loan->originals[part]);
        }
        loan->owned[part] = NULL;
        loan->model_count[part] = 0;
        loan->nearby[part] = false;
    }
    const RigState *rig = replacement ? replacement : &loan->original;
    if (rejected_body)
        show_notice(L"Машина возвращена. Не удалось установить новую навеску", 4500);
    if (rig->coupled && parts[TRACTOR] && parts[TRAILER])
        connect_trailer(parts[TRACTOR], parts[TRAILER], &rig->hitch);
    if (parts[TRACTOR] && !trailer_asset(rig->parts[TRACTOR].asset)) {
        if (session.driver && !FIELD(void *, session.driver, 0x10) &&
            GLOBAL(void *, 0xbb8228) == session.driver && session.world == game_world() &&
            session.steam.lobby && GLOBAL(void *, 0xbae098) &&
            FIELD(SteamId, GLOBAL(void *, 0xbae098), 0xf0) == session.steam.lobby)
            select_truck(parts[TRACTOR]);
    }
}

static bool is_parked_copy(const void *truck);

static void *previous_truck(const Fleet *loan) {
    if (present_part(loan->previous, loan->previous_id) && !find_truck(loan->previous, true) &&
        !find_truck(loan->previous, false) && !is_parked_copy(loan->previous))
        return loan->previous;
    /* A peer may now be using the original seat after a reciprocal exchange. */
    const Vector *list = truck_list();
    size_t count = vector_size(list->begin, list->end);
    for (size_t i = 0; i < count; ++i) {
        void *truck = list->begin[i];
        if (truck && owned_by_driver(session.driver, truck) && !find_truck(truck, true) &&
            !find_truck(truck, false) && !is_parked_copy(truck) &&
            !FIELD(void *, truck, 0x618) && FIELD(void *, truck, 0x18) && !standalone_trailer(truck))
            return truck;
    }
    return NULL;
}

static void retire_proxy(Fleet *loan) {
    for (unsigned part = 0; part < RIG_PARTS; ++part) {
        void *truck = loan->proxy[part];
        if (present_part(truck, loan->aliases[part])) {
            if (!winch_free(truck)) {
                void *tow = FIELD(void *, truck, 0x6b8) ? truck : FIELD(void *, truck, 0x6d8);
                if (present(tow))
                    PROC(void (*)(void *, unsigned), 0x8a5670)(tow, 1);
            }
            if (session.driver && FIELD(void *, session.driver, 0x10) == truck) {
                select_truck(previous_truck(loan));
                if (FIELD(void *, session.driver, 0x10) == truck)
                    select_truck(NULL);
            }
            void *tractor = FIELD(void *, truck, 0x618);
            if (present(tractor) && FIELD(void *, tractor, 0x620) == truck)
                detach_trailer(tractor);
            if (FIELD(void *, truck, 0x620))
                detach_trailer(truck);
            delete_truck(truck);
        }
        loan->proxy[part] = NULL;
    }
}

#include "CoopParking.h"
#if defined(COOP_PANEL) || defined(FUEL_TEST)
#include "FuelLogic.h"
#endif

/* Stock recovery calls this once the factory has built the new cab but
 * before it unregisters the old one. Only the simulator's alias changes.
 * The owner, initial ID, transaction and actual attachments stay bound.
 * When replacement is NULL this is the separate trailer deletion query. */
__declspec(dllexport) unsigned FleetRecovery(void *before, void *replacement) {
    if (!before || !session.world || session.world != game_world() || !session.driver ||
        GLOBAL(void *,0xbb8228) != session.driver || !session.steam.lobby) return 0;
    for (size_t i = 0; i < MAX_LOANS; ++i) {
        Fleet *loan = &session.loans[i];
        if (loan->phase != BORROWED) continue;
        if (!replacement) {
            if (loan->proxy[TRAILER] == before && present_part(before,loan->aliases[TRAILER])) return 1;
            continue;
        }
        if (loan->proxy[TRACTOR] != before || !present_part(before,loan->aliases[TRACTOR])) continue;
        const char *model = FIELD(const char *,replacement,0x10);
        uint16_t id = truck_id(replacement);
        char name[64];
        if (!model || id == INVALID_TRUCK || id == loan->aliases[TRAILER] ||
            !copy_asset(name,(const String *)(model+0x3a8)) ||
            strcmp(name,loan->original.parts[TRACTOR].asset)) return 0;
        loan->proxy[TRACTOR] = replacement;
        loan->capture_since = 0;
        if (id != loan->aliases[TRACTOR]) {
            loan->aliases[TRACTOR] = id;
            loan->confirmed = false;
            loan->since = GetTickCount64();
            ++loan->revision;
            publish(loan,ACCEPTED,NULL);
        }
        return 1;
    }
    return 0;
}

static void accept_request(Fleet *loan, const Message *packet, ULONGLONG now) {
    loan->ticket = packet->ticket;
    loan->publication = packet->publication;
    loan->revision = 0;
    loan->last_request = packet->ticket;
    loan->originals[TRACTOR] = packet->originals[TRACTOR];
    loan->originals[TRAILER] = INVALID_TRUCK;
    loan->aliases[TRACTOR] = loan->aliases[TRAILER] = INVALID_TRUCK;
    loan->confirmed = false;
    loan->cached_remote = false;
    memset(loan->sample_at,0,sizeof loan->sample_at);
    loan->intent = packet->intent;
    void *truck = parked_local(packet->originals[TRACTOR], packet->publication);
    void *trailer = truck ? FIELD(void *, truck, 0x620) : NULL;
    if (!winch_free(truck) || (packet->intent == SEAT && standalone_trailer(truck)) ||
        (packet->intent == TRAILER_FUEL && (trailer || !standalone_trailer(truck))) ||
        (trailer && (!present(trailer) || !winch_free(trailer) || truck_id(trailer) == INVALID_TRUCK ||
        FIELD(void *, trailer, 0x618) != truck || FIELD(void *, trailer, 0x620) || find_truck(trailer, true))) ||
        !capture_rig(truck, trailer, &loan->original)) {
        publish(loan, DECLINED, NULL);
        loan->phase = IDLE;
        return;
    }
    loan->owned[TRACTOR] = truck;
    loan->owned[TRAILER] = trailer;
    loan->originals[TRACTOR] = truck_id(truck);
    loan->originals[TRAILER] = truck_id(trailer);
    loan->phase = LENDING;
    loan->since = now;
    if (reserved_cart(loan)) {
        publish(loan, OFFER, &loan->original);
        return;
    }
    if (trailer)
        detach_trailer(truck);
    if ((!trailer || (!FIELD(void *, truck, 0x620) && !FIELD(void *, trailer, 0x618))) &&
        stash_owner(loan, TRACTOR, truck, loan->original.parts[TRACTOR].addon_count) &&
        (!trailer || stash_owner(loan, TRAILER, trailer, loan->original.parts[TRAILER].addon_count))) {
        publish(loan, OFFER, &loan->original);
    } else {
        restore_owner(loan, NULL);
        loan->phase = IDLE;
        publish(loan, DECLINED, NULL);
    }
}

static bool matching_rig(const Fleet *loan, const RigState *rig) {
    for (unsigned part = 0; part < RIG_PARTS; ++part)
        if (loan->originals[part] != INVALID_TRUCK && !same_truck(&loan->original.parts[part], &rig->parts[part]))
            return false;
    return true;
}

/* A loan keeps the same vehicle class and owner ID. A changed body can
 * affect limits. Never reject a whole return because the old limits differ.
 * The owner checks the new mounts locally and uses its own resource caps. */
static bool matching_chassis(const Fleet *loan, const RigState *rig) {
    for (unsigned part = 0; part < RIG_PARTS; ++part)
        if (loan->originals[part] != INVALID_TRUCK &&
            strcmp(loan->original.parts[part].asset,rig->parts[part].asset)) return false;
    return true;
}

static bool remember_proxy(Fleet *loan) {
    if (!present_part(loan->proxy[TRACTOR],loan->aliases[TRACTOR]) ||
        (loan->originals[TRAILER] != INVALID_TRUCK &&
         !present_part(loan->proxy[TRAILER],loan->aliases[TRAILER]))) return false;
    RigState latest;
    if (!capture_rig(loan->proxy[TRACTOR], loan->proxy[TRAILER], &latest))
        return false;
    if (!matching_chassis(loan,&latest)) return false;
    loan->returned = latest;
    return true;
}

/* A modded attachment can exceed the stock wire limits. Salvage each
 * available chassis independently, keeping the owner's mounts only for
 * a part we cannot represent. Do not invent a hitch after a detachment. */
static bool salvage_return(Fleet *loan) {
    RigState result = loan->original;
    result.coupled = false;
    memset(&result.hitch,0,sizeof result.hitch);
    unsigned captured = 0;
    for (unsigned part = 0; part < RIG_PARTS; ++part) {
        if (loan->originals[part] == INVALID_TRUCK) continue;
        loan->missing_parts |= 1u << part;
        void *truck = loan->proxy[part];
        if (!present_part(truck,loan->aliases[part])) continue;
        const TruckState *original = &loan->original.parts[part];
        TruckState copy;
        if (!capture(truck,&copy)) {
            if (!capture_chassis(truck,&copy)) continue;
            copy.addon_count = original->addon_count;
            memcpy(copy.addons,original->addons,sizeof copy.addons);
        }
        if (strcmp(copy.asset,original->asset) || !valid_state(&copy)) continue;
        result.parts[part] = copy;
        loan->missing_parts &= ~(1u << part);
        ++captured;
    }
    if (!captured) return false;
    if (captured == RIG_PARTS &&
        !capture_connection(loan->proxy[TRACTOR],loan->proxy[TRAILER],&result)) {
        result.coupled = false;
        memset(&result.hitch,0,sizeof result.hitch);
    }
    loan->returned = result;
    return true;
}

static void begin_return(Fleet *loan, bool force) {
    loan->capture_since = 0;
    loan->ack_since = 0;
    loan->have_snapshot = !force && !loan->missing_state && !loan->missing_parts &&
        read_levels(loan->proxy[0],loan->proxy[1],&loan->snapshot);
    if (force) retire_proxy(loan);
    loan->phase = RETURNING;
    ++loan->revision;
    loan->since = GetTickCount64();
    publish(loan,loan->missing_state ? DECLINED : RETURN,loan->missing_state ? NULL : &loan->returned);
}

static void return_proxy(Fleet *loan, bool force) {
    void *truck = loan->proxy[TRACTOR];
    void *trailer = loan->proxy[TRAILER];
    if (!force && FIELD(void *,session.driver,0x10) == truck) return;
    if (present_part(truck, loan->aliases[TRACTOR]) && winch_free(truck)) {
        void *coupled = FIELD(void *, truck, 0x620);
        if (coupled && coupled != trailer && present(coupled) && winch_free(coupled))
            detach_trailer(truck);
    }
    if (present_part(trailer, loan->aliases[TRAILER]) && winch_free(trailer)) {
        void *tow = FIELD(void *, trailer, 0x618);
        if (tow && tow != truck && present(tow) && winch_free(tow))
            detach_trailer(tow);
    }
    loan->missing_parts = 0;
    loan->missing_state = !remember_proxy(loan);
    if (loan->missing_state) {
        ULONGLONG now = GetTickCount64();
        if (!loan->capture_since) loan->capture_since = now;
        if (!force && now - loan->capture_since < 1500) return;
        loan->missing_state = !salvage_return(loan);
        show_notice(loan->missing_state ? L"Не удалось передать итоговое состояние машины" :
            L"Машина возвращается с неполными данными о навеске или прицепе",4500);
    }
    begin_return(loan,force);
}

/* Either channel may hold the cab. Only join two confirmed, single-part
 * loans from the same peer and epoch. Never release a foreign hitch. */
static Fleet *joint_partner(Fleet *loan, unsigned phase) {
    Fleet *other = transaction(loan->peer,loan->channel ^ (GIVE_SEAT ^ GIVE_WINCH));
    if (!other || other->peer_epoch != loan->peer_epoch || other->phase != phase ||
        !other->confirmed || !loan->confirmed || other->intent == TRAILER_FUEL ||
        loan->intent == TRAILER_FUEL || other->originals[1] != INVALID_TRUCK ||
        loan->originals[1] != INVALID_TRUCK || other->originals[0] == loan->originals[0] ||
        other->aliases[0] == loan->aliases[0]) return NULL;
    return other;
}

static bool return_joint(Fleet *cab, ULONGLONG now) {
    Fleet *cart = joint_partner(cab,BORROWED);
    void *truck = cab->proxy[0], *part = FIELD(void *,truck,0x620);
    if (!cart || !part || cart->proxy[0] != part || !present_part(part,cart->aliases[0]) ||
        FIELD(void *,part,0x618) != truck || !reserved_cart(cart) || standalone_trailer(truck) ||
        external_hitch(truck,part) || !winch_free(truck) || !winch_free(part) ||
        FIELD(void *,session.driver,0x10) == truck || selected_offer(cab,now)) return false;
#if defined(COOP_PANEL) || defined(FUEL_TEST)
    if (fuel_holds(cart,now)) return false;
#endif
    if (settling_after_tow(cab,now)) return true;
    if (!remember_proxy(cab) || !remember_proxy(cart) || !capture_connection(truck,part,&cab->returned)) {
        /* Unsupported mounts or socket names still get the normal salvage path. */
        if (!cab->capture_since) cab->capture_since = now;
        if (now - cab->capture_since >= 1500) detach_trailer(truck);
        return true;
    }
    cart->returned.coupled = true;
    cart->returned.hitch = cab->returned.hitch;
    cab->missing_parts = cart->missing_parts = 0;
    begin_return(cart,false);
    begin_return(cab,false);
    return true;
}

static bool joint_packet(const Fleet *loan, const Message *p) {
    return p->message == RETURN && p->coupled == JOINT_RETURN && matches(loan,p) &&
        p->revision > loan->revision && !memcmp(loan->originals,p->originals,sizeof loan->originals) &&
        !memcmp(loan->aliases,p->aliases,sizeof loan->aliases) && valid_state(&p->truck) &&
        !strcmp(loan->original.parts[0].asset,p->truck.asset);
}

/* Steam can deliver either half first. Do not move or acknowledge a single
 * chassis until both current transactions and the hitch have been validated. */
static void restore_joint(Fleet *cab, void *network, const Message *p, ULONGLONG now) {
    Fleet *cart = joint_partner(cab,LENDING);
    Message q;
    if (!cart || !reserved_cart(cart) || trailer_asset(cab->original.parts[0].asset) ||
        !joint_packet(cab,p) || !valid_hitch_point(&p->hitch.tractor) || !valid_hitch_point(&p->hitch.trailer) ||
        !receive(cart->peer,session.steam.self,cart->channel ^ 1u,&q) || !joint_packet(cart,&q) ||
        memcmp(&p->hitch,&q.hitch,sizeof p->hitch)) return;
    void *truck = cab->owned[0], *part = cart->owned[0];
    bool link = present_part(truck,cab->originals[0]) && present_part(part,cart->originals[0]) &&
        standalone_trailer(part) && winch_free(part) && !FIELD(void *,part,0x618) && !FIELD(void *,part,0x620);
    erase_remote(network,cab->peer,cab->aliases[0]);
    erase_remote(network,cart->peer,cart->aliases[0]);
    RigState state = {.parts = {q.truck}};
    restore_owner(cart,&state);
    state.parts[0] = p->truck;
    restore_owner(cab,&state);
    if (link) connect_trailer(truck,part,&p->hitch);
    cab->revision = p->revision;
    cart->revision = q.revision;
    cab->phase = cart->phase = ACKNOWLEDGING;
    cab->since = cart->since = cab->ack_since = cart->ack_since = now;
    publish(cart,ACK,NULL);
    publish(cab,ACK,NULL);
}

/* Keep each receipt bound to its own IDs, but reuse the two live proxies
 * as one parked rig once both ACKs and the new catalog have arrived. */
static void finish_joint(Fleet *loan, void *network, ULONGLONG now) {
    Fleet *other = joint_partner(loan,RETURNING);
    if (!other || !other->ack_since) return;
    Fleet *cab = reserved_cart(loan) ? other : loan;
    Fleet *cart = cab == loan ? other : loan;
    Fleet both = *cab;
    both.originals[1] = cart->originals[0];
    both.aliases[1] = cart->aliases[0];
    both.proxy[1] = cart->proxy[0];
    both.hidden[1] = cart->hidden[0];
    both.returned.parts[1] = cart->returned.parts[0];
    both.have_snapshot &= cart->have_snapshot;
    both.snapshot.parts[1] = cart->snapshot.parts[0];
    if (!present_part(both.proxy[0],both.aliases[0]) || !present_part(both.proxy[1],both.aliases[1]) ||
        FIELD(void *,both.proxy[0],0x620) != both.proxy[1] || FIELD(void *,both.proxy[1],0x618) != both.proxy[0] ||
        !park_returned(&both)) {
        if (now - loan->ack_since < 1500 && participant_epoch(loan->peer)) return;
        retire_proxy(&both);
        for (unsigned j=0; j<RIG_PARTS; ++j) show_parked_model(network,&both.hidden[j]);
    }
    cab->proxy[0] = cart->proxy[0] = NULL;
    cab->hidden[0] = cart->hidden[0] = (HiddenTruck){0};
    cab->phase = cart->phase = IDLE;
    publish(cart,HELLO,NULL);
    publish(cab,HELLO,NULL);
}

static void release_loan(Fleet *loan, void *network);

/* Steam member data is a snapshot, not an event queue. A repeated RETURN
 * only needs its receipt. Never reapply it to an already released truck. */
static void finish_receipt(Fleet *loan, const Message *packet, ULONGLONG now) {
    if (!packet || !matches(loan,packet)) return;
    if (packet->message == HELLO) {
        loan->phase = IDLE;
        return;
    }
    if (packet->revision != loan->revision || now - loan->since < 5000) return;
    if (packet->message != DECLINED && (packet->message != RETURN ||
        memcmp(packet->originals,loan->originals,sizeof loan->originals) ||
        memcmp(packet->aliases,loan->aliases,sizeof loan->aliases))) return;
    loan->since = now;
    publish(loan,ACK,NULL);
}

static void update_loan(Fleet *loan, void *network, const Message *packet, ULONGLONG now) {
    bool current = packet && matches(loan, packet);
    if ((loan->phase == LENDING || loan->phase == BORROWED) && !loan->confirmed &&
         (now - loan->since > 18000 || (current && packet->message == DECLINED))) {
        release_loan(loan, network);
        publish(loan, DECLINED, NULL);
        return;
    }
    if (loan->phase == LENDING && current) {
        bool same_ids = !memcmp(loan->originals, packet->originals, sizeof loan->originals);
        if (packet->message == ACCEPTED && same_ids) {
            if (packet->aliases[TRACTOR] == INVALID_TRUCK ||
                (packet->aliases[TRAILER] == INVALID_TRUCK) != (loan->originals[TRAILER] == INVALID_TRUCK) ||
                packet->aliases[TRACTOR] == packet->aliases[TRAILER])
                return;
            if (loan->confirmed && (packet->revision < loan->revision ||
                packet->aliases[TRAILER] != loan->aliases[TRAILER] ||
                (packet->revision == loan->revision && packet->aliases[TRACTOR] != loan->aliases[TRACTOR])))
                return;
            if (!loan->confirmed || packet->revision > loan->revision) {
                if (loan->confirmed && loan->aliases[TRACTOR] != packet->aliases[TRACTOR]) {
                    /* Let the native roster retire the old cab on removal.
                     * A delayed packet must not replace the new alias. */
                    mark_remote_loan(network,loan->peer,loan->aliases[TRACTOR]);
                    loan->since = now;
                }
                memcpy(loan->aliases, packet->aliases, sizeof loan->aliases);
                loan->revision = packet->revision;
                loan->confirmed = true;
                loan->ready_at = now;
                loan->ready_retries = 0;
                publish(loan, READY, NULL);
            } else if (loan->ready_retries < 2 && now - loan->ready_at >= 4000) {
                /* ACCEPTED remains visible while driving. Bound retries to
                 * the initial handshake and each garage alias change. */
                loan->ready_at = now;
                ++loan->ready_retries;
                publish(loan, READY, NULL);
            }
            if (loan->intent == TRAILER_FUEL) return;
            for (unsigned part = 0; part < RIG_PARTS; ++part)
                mark_remote_loan(network, loan->peer, loan->aliases[part]);
            cache_native_state(loan,network);
        }
        if (packet->message == RETURN && packet->coupled == JOINT_RETURN) {
            restore_joint(loan,network,packet,now);
            return;
        }
        if (packet->message == DECLINED || packet->message == RETURN) {
            if (packet->revision < loan->revision) return;
            RigState latest;
            const RigState *state = interrupted_state(loan);
            if (packet->message == RETURN) {
                if (!loan->confirmed || !same_ids || memcmp(loan->aliases, packet->aliases, sizeof loan->aliases) ||
                    !receive_rig(packet, &latest))
                    return;
                if (!matching_chassis(loan,&latest)) return;
                /* If a garage removed one part, retain its last validated
                 * network pose. The other part always uses the final state. */
                for (unsigned part=0; part<RIG_PARTS; ++part)
                    if (packet->missing_parts & (1u << part))
                        latest.parts[part] = state ? state->parts[part] : loan->original.parts[part];
                state = &latest;
            }
            for (unsigned part = 0; part < RIG_PARTS; ++part)
                if (loan->intent != TRAILER_FUEL && packet->aliases[part] == loan->aliases[part])
                    erase_remote(network, loan->peer, loan->aliases[part]);
            restore_owner(loan, state);
            loan->revision = packet->revision;
            loan->phase = ACKNOWLEDGING;
            loan->ack_since = loan->since = now;
            publish(loan, ACK, NULL);
        }
    } else if (loan->phase == REQUESTING) {
        RigState rig;
        if (current && packet->message == OFFER && receive_rig(packet, &rig)) {
            accept_offer(loan, network, packet, &rig, now);
        } else if (current && (packet->message == DECLINED || packet->message == ACK)) {
            cancel_request(loan,network);
            show_notice(L"Машина занята или больше недоступна", 2500);
            loan->phase = IDLE;
            publish(loan, HELLO, NULL);
        } else if (now - loan->since > 12000) {
            cancel_request(loan,network);
            show_notice(L"Нет ответа от владельца машины", 2500);
            publish(loan, DECLINED, NULL);
            loan->phase = IDLE;
        }
    } else if (loan->phase == BORROWED) {
        for (unsigned part = 0; part < RIG_PARTS; ++part)
            hide_parked_model(network,&loan->hidden[part],loan->peer,loan->originals[part]);
        if (current && packet->message == READY && packet->revision == loan->revision &&
            !memcmp(loan->aliases, packet->aliases, sizeof loan->aliases))
            loan->confirmed = true;
        if (!loan->confirmed)
            return;
        void *truck = loan->proxy[TRACTOR];
        void *trailer = loan->proxy[TRAILER];
        if (!present_part(truck, loan->aliases[TRACTOR])) {
            return_proxy(loan, true);
            return;
        }
        /* Dropping or removing a trailer must not eject the driver. */
        if (trailer && !present_part(trailer,loan->aliases[TRAILER])) {
            loan->proxy[TRAILER] = NULL;
            trailer = NULL;
        }
        if (selected_offer(loan,now)) {
            pending_seat.until = 0;
            if (pending_seat.recall) {
                recall_confirmed(loan);
                /* The factory may have destroyed both original pointers. */
                return;
            }
            select_truck(truck);
        }
#if defined(COOP_PANEL) || defined(FUEL_TEST)
        if(fuel_holds(loan,now))return;
#endif
        if (!trailer && FIELD(void *,truck,0x620) && return_joint(loan,now)) return;
        bool attached = external_hitch(truck,trailer) || !winch_free(truck) || (trailer && !winch_free(trailer));
        if (!attached && FIELD(void *, session.driver, 0x10) != truck) {
            if (loan->servicing && service_in_progress(loan,now)) return;
            if (loan->was_towed && settling_after_tow(loan,now)) return;
            return_proxy(loan, false);
        } else {
            loan->was_towed = attached;
            loan->released_at = 0;
            loan->servicing = false;
            loan->capture_since = 0;
        }
    } else if (loan->phase == RETURNING && current && packet->message == ACK &&
               packet->revision == loan->revision) {
        if (!loan->ack_since) loan->ack_since = now;
        if (!loan->missing_state && loan->returned.coupled && loan->originals[1] == INVALID_TRUCK) {
            finish_joint(loan,network,now);
            return;
        }
        if (!park_returned(loan)) {
            if (loan->proxy[0] && now - loan->ack_since < 1500 && participant_epoch(loan->peer)) return;
            retire_proxy(loan);
        }
        for (unsigned part = 0; part < RIG_PARTS; ++part)
            show_parked_model(network, &loan->hidden[part]);
        loan->phase = IDLE;
        publish(loan, HELLO, NULL);
    } else if (loan->phase == RETURNING && now - loan->since > 5000) {
        loan->since = now;
        if (loan->missing_state) publish(loan, DECLINED, NULL);
        else publish(loan, RETURN, &loan->returned);
    } else if (loan->phase == ACKNOWLEDGING) {
        finish_receipt(loan,packet,now);
    }
}

static void release_loan(Fleet *loan, void *network) {
    retire_proxy(loan);
    restore_owner(loan, interrupted_state(loan));
    for (unsigned part = 0; part < RIG_PARTS; ++part)
        show_parked_model(network, &loan->hidden[part]);
    loan->phase = IDLE;
}

static void clear_peer(Fleet *loan, void *network) {
    release_loan(loan, network);
    char key[FLEET_KEY_BYTES];
    const Steam *steam = &session.steam;
    for (unsigned part = 0; part < RIG_PARTS; ++part) {
        member_key(key, loan->peer, part, loan->channel);
        steam->set(steam->matchmaking, steam->lobby, key, "");
    }
    memset(loan, 0, sizeof *loan);
}

static Fleet *transaction(SteamId peer, unsigned channel) {
    for (size_t i = 0; i < MAX_LOANS; ++i) {
        Fleet *loan = &session.loans[i];
        if (loan->peer == peer && loan->channel == channel)
            return loan;
    }
    return NULL;
}

static void track_peers(const SteamId *peers, size_t count, const SteamId *members, size_t member_count) {
    for (size_t i = 0; i < count; ++i) {
        SteamId peer = peers[i];
        if (peer == session.steam.self || !includes(members, member_count, peer))
            continue;
        for (unsigned channel = 0; channel < CHANNELS; ++channel) {
            Fleet *free_slot = NULL;
            bool tracked = false;
            for (size_t slot = 0; slot < MAX_PEERS; ++slot) {
                Fleet *loan = &session.loans[channel * MAX_PEERS + slot];
                tracked |= loan->peer == peer;
                if (!loan->peer && !free_slot)
                    free_slot = loan;
            }
            if (!tracked && free_slot) {
                uint64_t nonce = random_ticket();
                if (nonce) {
                    *free_slot = (Fleet){.peer = peer, .nonce = nonce, .channel = channel,
                        .intent = channel >= GIVE_WINCH ? WINCH : SEAT,
                        .originals = {INVALID_TRUCK, INVALID_TRUCK}, .aliases = {INVALID_TRUCK, INVALID_TRUCK}};
                    publish(free_slot, HELLO, NULL);
                }
            }
        }
    }
}

static void poll_peer(Fleet *loan, void *network, bool authorized, bool in_lobby, ULONGLONG now) {
    if (!in_lobby) {
        if (!loan->missing_since)
            loan->missing_since = now;
        else if (now - loan->missing_since >= 2000)
            clear_peer(loan, network);
        return;
    }
    loan->missing_since = 0;
    if (!authorized && (loan->phase == IDLE ||
        (loan->phase == ACKNOWLEDGING && now - loan->ack_since > 15000))) {
        clear_peer(loan, network);
        return;
    }
    Message packet;
    bool received = receive(loan->peer, session.steam.self, loan->channel ^ 1u, &packet);
    if (received && (packet.sender != loan->peer_nonce || packet.epoch != loan->peer_epoch)) {
        if (loan->peer_nonce && loan->phase != IDLE)
            release_loan(loan, network);
        loan->last_request = 0;
        loan->peer_nonce = packet.sender;
        loan->peer_epoch = packet.epoch;
        loan->greeted = false;
        if (loan->phase == IDLE)
            publish(loan, HELLO, NULL);
    }
    if (received && packet.receiver == loan->nonce) loan->greeted = true;
    bool request = received && packet.message == REQUEST && packet.receiver == loan->nonce &&
        packet.ticket && packet.ticket != loan->last_request &&
        packet.originals[TRACTOR] != INVALID_TRUCK && packet.publication &&
        (packet.intent == SEAT || packet.intent == WINCH || packet.intent == TRAILER_FUEL);
    if (authorized && request && participant_epoch(loan->peer) == packet.epoch && !(loan->channel & 1u)) {
        /* Steam may coalesce a declined offer and the next request under
         * this key. An accepted vehicle must still complete its return. */
        if (loan->phase == LENDING && !loan->confirmed) release_loan(loan,network);
        if (loan->phase == IDLE || loan->phase == ACKNOWLEDGING) {
            accept_request(loan, &packet, now);
            return;
        }
    }
    if (loan->phase != IDLE)
        update_loan(loan, network, received ? &packet : NULL, now);
}

static bool matching_offer(const Message *accepted, const Message *offered) {
    return (offered->message == OFFER || offered->message == READY) &&
        accepted->publication == offered->publication && accepted->ticket && accepted->ticket == offered->ticket &&
        (offered->message == OFFER || (offered->revision == accepted->revision &&
            !memcmp(accepted->aliases,offered->aliases,sizeof accepted->aliases))) &&
        accepted->sender == offered->receiver && accepted->receiver == offered->sender &&
        !memcmp(accepted->originals, offered->originals, sizeof accepted->originals) &&
        accepted->intent == offered->intent && accepted->aliases[TRACTOR] != INVALID_TRUCK;
}

static void observe_channel(unsigned channel, bool observed[MAX_OBSERVED], void *network, const SteamId *peers, size_t count, const SteamId *members, size_t member_count) {
    for (size_t i = 0; i < count; ++i) {
        SteamId borrower = peers[i];
        if (borrower == session.steam.self || !includes(members, member_count, borrower))
            continue;
        for (size_t j = 0; j < count; ++j) {
            SteamId owner = peers[j];
            if (owner == borrower || owner == session.steam.self || !includes(members, member_count, owner))
                continue;
            Message accepted, offered;
            if (!receive(borrower, owner, channel, &accepted) ||
                accepted.message != ACCEPTED ||
                !receive(owner, borrower, channel ^ 1u, &offered) || !matching_offer(&accepted, &offered))
                continue;
            size_t slot = MAX_OBSERVED;
            for (size_t s = 0; s < MAX_OBSERVED; ++s) {
                if (session.observed[s].borrower == borrower && session.observed[s].owner == owner &&
                    session.observed[s].channel == channel) {
                    slot = s;
                    break;
                }
                if (!session.observed[s].borrower && slot == MAX_OBSERVED)
                    slot = s;
            }
            if (slot == MAX_OBSERVED)
                continue;
            ObservedLoan *view = &session.observed[slot];
            if (view->ticket != accepted.ticket || memcmp(view->aliases, accepted.aliases, sizeof view->aliases)) {
                for (unsigned part = 0; part < RIG_PARTS; ++part)
                    show_parked_model(network, &view->parked[part]);
                *view = (ObservedLoan){.borrower = borrower, .owner = owner, .channel = channel, .ticket = accepted.ticket};
                memcpy(view->aliases, accepted.aliases, sizeof view->aliases);
            }
            for (unsigned part = 0; part < RIG_PARTS; ++part) {
                hide_parked_model(network, &view->parked[part], owner, accepted.originals[part]);
                mark_remote_loan(network, borrower, accepted.aliases[part]);
            }
            observed[slot] = true;
        }
    }
}

static void observe_loans(void *network, const SteamId *peers, size_t count, const SteamId *members, size_t member_count) {
    bool observed[MAX_OBSERVED] = {0};
    observe_channel(TAKE_SEAT, observed, network, peers, count, members, member_count);
    observe_channel(TAKE_WINCH, observed, network, peers, count, members, member_count);
    for (size_t i = 0; i < MAX_OBSERVED; ++i) {
        ObservedLoan *view = &session.observed[i];
        if (view->borrower && !observed[i]) {
            for (unsigned part = 0; part < RIG_PARTS; ++part)
                show_parked_model(network, &view->parked[part]);
            *view = (ObservedLoan){0};
        }
    }
}

static void close_session(void *network) {
    close_parking(network);
    for (size_t i = MAX_LOANS; i > 0; --i)
        release_loan(&session.loans[i - 1], network);
    for (size_t i = 0; i < MAX_OBSERVED; ++i) {
        for (unsigned part = 0; part < RIG_PARTS; ++part)
            show_parked_model(network, &session.observed[i].parked[part]);
    }
    memset(&session, 0, sizeof session);
    reset_access();
    reset_parking();
    hide_notice();
}

__declspec(dllexport) void FleetTick(void) {
    if (!game)
        game = (uintptr_t)GetModuleHandleW(NULL);
#ifdef COOP_PANEL
    unsigned wanted=normalized((unsigned)InterlockedCompareExchange(&desired,0,0));
    if(running==VANILLA)return;
    if(running==LOCAL_ONLY)wanted &= ~NETWORK_FLAGS;
    bool busy=false;
    for(unsigned i=0;i<MAX_LOANS;i++)
        if(session.loans[i].phase!=IDLE) busy=true;
    for(size_t i=0;i<mirror_count&&!busy && session.world==game_world();i++)
        if(tow_started(&mirrors[i]) || (mirrors[i].changed_at && memcmp(&mirrors[i].initial,&mirrors[i].observed,sizeof(Levels)))) busy=true;
    unsigned hold=busy ? ((enabled^wanted)&GROUP) : 0;
    enabled=(wanted^hold)&0x1fff;
    InterlockedExchange(&deferred,hold!=0);
    update_effect_options(enabled,wanted>>16);
    if (!game_world() || !GLOBAL(void *, 0xbae098)) InterlockedExchange(&statistics,0);
#endif
    bool configuring = update_controls();
    bool grant = edge(VK_F7, &permit_down) && !configuring;

    void *world = game_world();
    void *driver = GLOBAL(void *, 0xbb8228);
    void *network = GLOBAL(void *, 0xbae098);
    SteamId lobby = network && !GLOBAL(uint8_t, 0xb7afbe) ? FIELD(SteamId, network, 0xf0) : 0;
#ifdef COOP_PANEL
    /* Local fuel transfers also need to remember an owned cart after
     * detaching. This path does not require a Steam lobby or a catalog. */
    static void *fuel_world, *fuel_driver;
    static void *last_cab, *last_cart;
    if (fuel_world!=world || fuel_driver!=driver) {
        memset(local_trailers,0,sizeof local_trailers);
        fuel_world=world;
        fuel_driver=driver;
        last_cab=last_cart=NULL;
    }
    if (world && driver && OPTION(FUEL) && (running==LOCAL_ONLY || ((lobby>>52)&15)!=8)) {
        void *cab=FIELD(void *,driver,0x10);
        void *cart=cab ? FIELD(void *,cab,0x620) : NULL;
        if (cart && (cab!=last_cab || cart!=last_cart)) {
            observe_driver_hitch(driver,cab,cart);
            if (!present(cart) || !known_trailer(cart)) cart=NULL;
        }
        last_cab=cab;
        last_cart=cart;
    }
    /* Local consent only reads the current member list. Never publish,
     * discover, clean up a catalog or enter the transfer loop in this mode. */
    if(running==LOCAL_ONLY){
        fuel_tick(world,driver,lobby,GetTickCount64());
        if(!world || !driver || !(enabled&(ROPE_YES|LOG_YES)) || ((lobby>>52)&15)!=8 ||
           session.world!=world || session.driver!=driver || session.steam.lobby!=lobby){
            if(session.world){memset(&session,0,sizeof session);reset_access();}
            if(world && driver && (enabled&(ROPE_YES|LOG_YES)) && ((lobby>>52)&15)==8){
                Steam steam={0};
                if(open_steam(&steam,lobby)){
                    session.steam=steam;session.world=world;session.driver=driver;
                }
            }
        }
        if(grant && session.world && active_window()){
            access_disabled=!access_disabled;
            show_notice(access_disabled?L"Автоответы отключены":L"Автоответы по настройкам F5",2500);
        }
        return;
    }
#endif
    if (session.world && session.world != world) {
        memset(&session, 0, sizeof session);
        reset_access();
        reset_parking();
        hide_notice();
    }
    if (session.world && (session.driver != driver || session.steam.lobby != lobby)) {
        session.driver = driver;
        close_session(network);
    }
#ifdef COOP_PANEL
    if(!world || !driver || ((lobby>>52)&15)!=8)fuel_tick(world,driver,lobby,GetTickCount64());
#endif
    if (!world || !driver)
        return;
    if (((lobby >> 52) & 15) != 8) {
#ifdef COOP_PANEL
        InterlockedExchange(&statistics,0);
#endif
        return;
    }

    ULONGLONG now = GetTickCount64();
    if (now < next_poll && !grant) return;
    next_poll = now + 100;
    SteamId permits[MAX_PEERS];
    if (!session.world) {
        Steam steam = {0};
        if (!open_steam(&steam, lobby))
            return;
        session.epoch = random_ticket();
        if (!session.epoch) return;
        session.steam = steam;
        session.world = world;
        session.driver = driver;
    }
    SteamId members[MAX_MEMBERS];
    size_t member_count = lobby_members(&session.steam, members);
    if (grant && active_window()) {
        access_disabled = !access_disabled;
        pending_seat.until = 0;
        show_notice(access_disabled ? L"Общий парк отключён" : L"Общий парк включён", 2700);
    }
    discover_parking(members, member_count);
#ifdef COOP_PANEL
    LONG compatible=0;
    for(size_t i=0;i<trusted_count;i++) if(parking_participant(trusted[i])) ++compatible;
    InterlockedExchange(&statistics, (LONG)(member_count<<8)|compatible);
#endif
    size_t permit_count = read_permits(lobby, permits);
    for (size_t i = 0; i < MAX_LOANS; ++i) {
        Fleet *loan = &session.loans[i];
        if (!loan->peer) continue;
        poll_peer(loan, network, includes(permits, permit_count, loan->peer),
            includes(members, member_count, loan->peer), now);
    }
    track_peers(permits, permit_count, members, member_count);
    observe_loans(network, permits, permit_count, members, member_count);
    publish_parking(now);
    sync_parking(network, now);
    finish_seat_change(now);
#ifdef COOP_PANEL
    fuel_tick(world,driver,lobby,now);
#endif
}

__declspec(dllexport) bool FleetIsLent(const void *truck) {
    const Fleet *loan = find_truck(truck,true);
    return loan && !reserved_cart(loan);
}

__declspec(dllexport) bool FleetIsBorrowed(const void *truck) {
    return (truck && truck == placing_truck) || find_truck(truck, false) != NULL || mirror_for(truck) != NULL;
}

__declspec(dllexport) unsigned FleetCollectMode(const void *truck) {
    if (!truck || !session.world || session.world != game_world())
        return COLLECT_NORMALLY;
    const Fleet *temporary = find_truck(truck,false);
    /* A reserved cart keeps ticking locally. Only the tow operator should
     * publish its movement while the owner waits for the final pose. */
    const Fleet *owner = find_truck(truck,true);
    if ((owner && owner->intent != TRAILER_FUEL) || mirror_for(truck) ||
        (temporary && (temporary->phase == RETURNING || temporary->intent == TRAILER_FUEL)))
        return COLLECT_SKIP;
    bool borrowed = FleetIsBorrowed(truck);
    bool restored = false;
    for (size_t i = 0; i < sizeof session.restored / sizeof session.restored[0] && !borrowed && !restored; ++i) {
        const RestoredPart *r = &session.restored[i];
        if (truck == r->truck && truck_id(truck) == r->id && GetTickCount64() < r->until)
            restored = true;
    }
    if (!borrowed && !restored)
        return COLLECT_NORMALLY;
    const void *model = FIELD(void *, truck, 0x10);
    if (!model || !FIELD(void *, truck, 0x18) || !FIELD(void *, model, 0x1a0) || truck_id(truck) == INVALID_TRUCK)
        return COLLECT_NORMALLY;
    /* The stock serializer uses the model's bone transforms, including for
     * sleeping trucks. Its wheel array starts at +0x168 and has a fixed limit. */
    void **first = FIELD(void **, truck, 0x168);
    void **last = FIELD(void **, truck, 0x170);
    size_t wheels = vector_size(first, last);
    if ((first != last && !wheels) || wheels > (0x430 - 0x30) / 14)
        return COLLECT_NORMALLY;
    for (size_t i = 0; i <= wheels; ++i) {
        const void *part = i ? first[i-1] : model;
        const void *asset = part ? FIELD(void *, part, 0x60) : NULL;
        if (!asset || !FIELD(void *, asset, 0x50) || !FIELD(void *, part, 0x68))
            return COLLECT_NORMALLY;
    }
    return COLLECT_FULL;
}

static bool save_coupling(const Fleet *loan) {
    void *truck = loan->owned[TRACTOR];
    void *trailer = loan->owned[TRAILER];
    if (!loan->original.coupled || !present_part(truck, loan->originals[TRACTOR]) ||
        !present_part(trailer, loan->originals[TRAILER]) || FIELD(void *, truck, 0x620) ||
        FIELD(void *, trailer, 0x618))
        return false;
    NativeHitch hitch = native_hitch(&loan->original.hitch);
    PROC(void (*)(void *, const NativeHitch *), 0x159e0)((char *)truck + 0x5b8, &hitch);
    FIELD(void *, truck, 0x620) = trailer;
    FIELD(void *, trailer, 0x618) = truck;
    return true;
}

/* The world list alone is not enough: a retained chassis can still point
 * at an omitted trailer (or vice versa). Mask only the retained endpoint
 * in the save view. Never call the physics detach routine while saving. */
typedef struct { void **slot; void *value; } SaveLink;
enum { MAX_SAVE_LINKS = 2 * RIG_PARTS * (MAX_PARKED + MAX_LOANS) };
static SaveLink save_links[MAX_SAVE_LINKS];
static size_t save_link_count;

static void mask_save_links(void *temporary) {
    const unsigned ends[] = {0x618,0x620};
    for (unsigned i=0; i<2; ++i) {
        void *other = FIELD(void *,temporary,ends[i]);
        if (!present(other) || FleetIsBorrowed(other)) continue;
        void **slot = &FIELD(void *,other,ends[1-i]);
        if (*slot != temporary || save_link_count >= MAX_SAVE_LINKS) continue;
        save_links[save_link_count++] = (SaveLink){slot,temporary};
        *slot = NULL;
    }
}

static void restore_save_links(void) {
    while (save_link_count) {
        SaveLink link = save_links[--save_link_count];
        *link.slot = link.value;
    }
}

__declspec(dllexport) void FleetBuildSave(void *buffer) {
    if (!game)
        game = (uintptr_t)GetModuleHandleW(NULL);
    void (*build)(void *) = PROC(void (*)(void *), 0x72f430);
    if (!session.driver || !session.world || session.world != game_world()) {
        build(buffer);
        return;
    }
    Vector *list = truck_list(), real = *list;
    void **selected = (void **)((char *)session.driver + 0x10);
    void *original = *selected;
    bool restored[MAX_LOANS] = {0};
    bool filter = mirror_count != 0;
    for (size_t i = 0; !filter && i < MAX_LOANS; ++i)
        filter = session.loans[i].proxy[TRACTOR] || session.loans[i].proxy[TRAILER];
    if (filter && real.begin != real.end && !vector_size(real.begin,real.end)) {
        build(buffer);
        return;
    }
    __try {
        for (size_t i = 0; i < MAX_LOANS; ++i)
            restored[i] = save_coupling(&session.loans[i]);
        if (filter) {
            void **next = saved_trucks;
            for (void **slot = real.begin; slot != real.end; ++slot) {
                /* Check both address and native ID after a garage rebuild. */
                if (*slot && FleetIsBorrowed(*slot))
                    mask_save_links(*slot);
                else
                    *next++ = *slot;
            }
            const Fleet *loan = find_truck(original,false);
            if (loan) {
                /* A reciprocally lent cab remains in its owner's save even
                 * while temporarily unavailable for normal seat selection. */
                *selected = present_part(loan->previous,loan->previous_id) &&
                    !FleetIsBorrowed(loan->previous) ? loan->previous : previous_truck(loan);
            }
            if (FleetIsBorrowed(*selected))
                *selected = NULL;
            *list = (Vector){saved_trucks, next, next};
        }
        build(buffer);
    } __finally {
        if (filter) {
            *list = real;
            *selected = original;
            restore_save_links();
        }
        for (size_t i = 0; i < MAX_LOANS; ++i) {
            if (restored[i]) {
                Fleet *loan = &session.loans[i];
                FIELD(void *, loan->owned[TRACTOR], 0x620) = NULL;
                FIELD(void *, loan->owned[TRAILER], 0x618) = NULL;
            }
        }
    }
}
