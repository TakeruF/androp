// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

#import "PhotosImportQueueProbe.h"
#import <stdatomic.h>

static atomic_ulong transactions;
static atomic_ulong resources;
static _Atomic(double) creationTimestamp;
static _Atomic(double) lastLatitude;
static _Atomic(double) lastLongitude;

@implementation PhotosImportQueueProbe
- (void)performChanges:(dispatch_block_t)changes
    completionHandler:(void (^)(BOOL, NSError *))completionHandler {
    // As in PhotoKit, invoke the unannotated change block on a serial queue
    // outside MainActor. An inherited actor check traps here before the fix.
    dispatch_queue_t queue = dispatch_queue_create("org.androp.tests.photos-transaction", DISPATCH_QUEUE_SERIAL);
    dispatch_async(queue, ^{
        changes();
        atomic_fetch_add(&transactions, 1);
        completionHandler(YES, nil);
    });
}
+ (NSUInteger)transactionCount { return atomic_load(&transactions); }
@end

@implementation PhotosImportAssetProbe
@synthesize creationDate = _creationDate;
@synthesize location = _location;
- (void)setLocation:(CLLocation *)location {
    dispatch_assert_queue_not(dispatch_get_main_queue());
    _location = location;
    atomic_store(&lastLatitude, location.coordinate.latitude);
    atomic_store(&lastLongitude, location.coordinate.longitude);
}
- (void)setCreationDate:(NSDate *)creationDate {
    dispatch_assert_queue_not(dispatch_get_main_queue());
    _creationDate = creationDate;
    atomic_store(&creationTimestamp, creationDate.timeIntervalSince1970);
}
+ (BOOL)supportsAssetResourceTypes:(NSArray<NSNumber *> *)types { return types.count > 0; }
+ (instancetype)creationRequestForAsset {
    dispatch_assert_queue_not(dispatch_get_main_queue());
    return [[self alloc] init];
}
+ (NSUInteger)resourceCount { return atomic_load(&resources); }
+ (NSTimeInterval)lastCreationTimestamp { return atomic_load(&creationTimestamp); }
+ (CLLocationCoordinate2D)lastCoordinate {
    return CLLocationCoordinate2DMake(atomic_load(&lastLatitude), atomic_load(&lastLongitude));
}
- (void)addResourceWithType:(PHAssetResourceType)type
                   fileURL:(NSURL *)url
                   options:(PHAssetResourceCreationOptions *)options {
    dispatch_assert_queue_not(dispatch_get_main_queue());
    NSCAssert(type == PHAssetResourceTypePhoto || type == PHAssetResourceTypeVideo, @"Unexpected resource type");
    NSCAssert(!options.shouldMoveFile, @"Received originals must remain in place");
    NSCAssert([[NSFileManager defaultManager] fileExistsAtPath:url.path], @"Missing received resource");
    atomic_fetch_add(&resources, 1);
}
@end
